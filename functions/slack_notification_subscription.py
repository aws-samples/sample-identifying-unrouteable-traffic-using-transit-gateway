import json
import logging
import os
import boto3
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError
from datetime import datetime
from datetime import timedelta
import dateutil.tz

from botocore.exceptions import ClientError

SLACK_HOOK_URL_SECRET_KEY = os.environ["SLACK_HOOK_URL_SECRET_KEY"]

LOGGER = logging.getLogger()
LOGGER.setLevel(os.getenv("LOG_LEVEL", logging.INFO))
SLACK_NOTIFICATION_COOLDOWN = 30  # Time in minutes to wait before sending the same message


def _get_start_time(start_timestamp):
    utc_dt = datetime.utcfromtimestamp(start_timestamp)
    tz = dateutil.tz.gettz("America/Los_Angeles")
    dt = utc_dt.astimezone(tz)

    return dt.strftime("%m-%d-%Y %I:%M:%S %p %Z%z")


def handler(event, context):
    LOGGER.info(f"Event received: {event}")
    for message in event["Records"]:
        slack_message = _build_slack_message(json.loads(message["Sns"]["Message"]))
        _send_slack_message(slack_message)


def _build_slack_message(message):
    return {
        "start": _get_start_time(message["start"]),
        "src_address": f'{message["src_address"]}:{message["src_port"]}',
        "src_attachment_name": message["src_attachment_name"],
        "src_region": message["src_region"],
        "src_account": message["src_account"],
        "src_attachment_id": message["src_attachment_id"],
        "dest_address": f'{message["dest_address"]}:{message["dest_port"]}',
        "dest_attachment_name": message["dest_attachment_name"],
        "dest_region": message["dest_region"],
        "dest_account": message["dest_account"],
        "dest_attachment_id": message["dest_attachment_id"],
    }


def _message_should_be_ignored(slack_message):
    if _message_sent_recently(slack_message):
        LOGGER.info("Slack message sent recently. Skipping this duplicate message")
        return True

    return False



def _send_slack_message(slack_message):
    LOGGER.info(f"Slack message: {slack_message}")
    if _message_should_be_ignored(slack_message):
        return
    req = Request(
        _get_secret(SLACK_HOOK_URL_SECRET_KEY),
        data=json.dumps(slack_message).encode("utf-8"),
        headers={"content-type": "application/json"},
    )
    try:
        response = urlopen(req)
        LOGGER.info(f"Message sent to Slack successfully! Slack response: {response.read()}")
        _insert_dynamodb_item(slack_message)
    except HTTPError as e:
        LOGGER.error(f"Request failed : {e.code} {e.reason}")
    except URLError as e:
        LOGGER.error(f"Server connection failed: {e.reason}")


def _message_sent_recently(slack_message):
    dynamodb_client = boto3.client("dynamodb")
    current_timestamp = str(int(datetime.timestamp(datetime.now())))
    # Only include the IP address and throw away the port
    src_address = slack_message["src_address"].split(':')[0]
    dest_address = slack_message["dest_address"].split(':')[0]
    try:
        response = dynamodb_client.query(
            TableName=os.environ["DYNAMODB_TABLE_NAME"],
            KeyConditionExpression="pk = :pk AND sk = :sk",
            FilterExpression="#ttl >= :current_timestamp",
            ExpressionAttributeNames={
                '#ttl': 'ttl'
            },
            ExpressionAttributeValues={
                ":pk": {"S": src_address},
                ":sk": {"S": dest_address},
                ":current_timestamp": {'N': current_timestamp}
            }
        )
    except ClientError as e:
        LOGGER.error(e.response["Error"]["Message"])
        return False
    else:
        LOGGER.debug(f'DynamoDB query response: {response}')
        items = response.get("Items")
        if items is not None and len(items) > 0:
            return True

    return False


def _insert_dynamodb_item(slack_message):
    dynamo_db_table = os.environ["DYNAMODB_TABLE_NAME"]
    # Only include the IP address and throw away the port
    src_address = slack_message["src_address"].split(':')[0]
    dest_address = slack_message["dest_address"].split(':')[0]
    ttl = str(int(datetime.timestamp(datetime.now() + timedelta(minutes=SLACK_NOTIFICATION_COOLDOWN))))
    LOGGER.debug(
        f'Inserting pk={src_address} and sk={dest_address} into {dynamo_db_table}. '
        f"TTL={ttl}"
    )

    dynamodb_client = boto3.client("dynamodb")
    response = dynamodb_client.put_item(
        TableName=dynamo_db_table,
        Item={
            "pk": {"S": src_address},
            "sk": {"S": dest_address},
            "ttl": {"N": ttl},
        },
    )
    LOGGER.debug(f"DynamoDB insert response: {response}")


def _get_secret(secret_key):
    region_name = os.environ["AWS_REGION"]
    # create a Secrets Manager client
    session = boto3.session.Session()
    client = session.client(service_name="secretsmanager", region_name=region_name)
    try:
        get_secret_value_response = client.get_secret_value(SecretId=secret_key)
    except ClientError as e:
        if e.response["Error"]["Code"] == "AccessDeniedException":
            LOGGER.warning(f"Access was denied for key: {secret_key}, skipping")
            return None
        else:
            LOGGER.error(f"There was an error with the secret: {secret_key}", e.response)
            return None
    finally:
        if "SecretString" in get_secret_value_response:
            return get_secret_value_response["SecretString"]
        else:
            return None
