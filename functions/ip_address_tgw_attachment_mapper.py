import logging
import os
import json
import boto3
from ipaddress import ip_address, ip_network

LOGGER = logging.getLogger()
LOGGER.setLevel(os.getenv("LOG_LEVEL", logging.INFO))


def handler(event, context):
    LOGGER.info(f"Event received: {event}")
    LOGGER.info("Starting IP mapper...")

    flow_logs_bucket = os.environ.get("FLOW_LOGS_BUCKET")
    attachments = _get_attachments(flow_logs_bucket)

    created_attachments = set()
    sns_message_count = 0
    ip_address_attachment_map = {}

    for record in event["Records"]:
        LOGGER.debug(f"Processing records {record['body']}")
        captured_traffic = json.loads(record["body"])
        receipt_handle = record["receiptHandle"]

        for traffic in captured_traffic:
            src_attachment = _ip_to_attachment(traffic["src_address"], ip_address_attachment_map, attachments)
            dest_attachment = _ip_to_attachment(traffic["dest_address"], ip_address_attachment_map, attachments)

            src_attachment["address"] = traffic["src_address"]
            dest_attachment["address"] = traffic["dest_address"]
            src_attachment["port"] = traffic["src_port"]
            dest_attachment["port"] = traffic["dest_port"]

            sns_message_count = _send_notification(src_attachment, dest_attachment, traffic["start"], created_attachments, sns_message_count)
        _delete_processed_message_from_sqs(receipt_handle)
    LOGGER.info(f"Mapping complete! Sent {sns_message_count} messages to SNS")



def _ip_to_attachment(traffic_ip_address: str, ip_address_attachment_dict: dict, attachments: dict):

    try:
        ip_address(traffic_ip_address)
    except ValueError as e:
        LOGGER.warning(f"{traffic_ip_address} is not an IP address: {e}")
        return None

    if ip_address_attachment_dict.get(traffic_ip_address):
        LOGGER.debug(f"Returning cached attachment for {traffic_ip_address}")
        return ip_address_attachment_dict[traffic_ip_address]

    LOGGER.debug(f"Mapping attachment to IP {traffic_ip_address}")
    try:
        smallest_block = 0
        target_tgw_attachment = None

        # Search for the target transit gateway attachment based on the ip address being inside the cidr block
        region_cidr_map = json.loads(os.environ.get("REGIONAL_CIDRS"))
        region = next((region for cidr, region in region_cidr_map.items() if ip_address(traffic_ip_address) in ip_network(cidr)), None)

        unknown_attachment = {
            "attachment_arn": "Unknown",
            "attachment_id": "Unknown",
            "attachment_name": "Unknown",
            "attachment_region": "Unknown",
            "attachment_resource_owner": "Unknown",
            "address": traffic_ip_address,
            "port": "Unknown"
        }

        if not region:
            LOGGER.warning(f"No region found for IP address {traffic_ip_address}")
            ip_address_attachment_dict[traffic_ip_address] = unknown_attachment
            return unknown_attachment
        regional_attachments = attachments.get(region, {})
        for tgw_attachment in regional_attachments.values():
            for cidr in tgw_attachment["cidrs"]:
                if ip_address(traffic_ip_address) in ip_network(cidr) and int(cidr.split("/")[1]) > smallest_block:
                    smallest_block = int(cidr.split("/")[1])
                    target_tgw_attachment = tgw_attachment

        if target_tgw_attachment is None:
            unknown_attachment["region"] = region
            ip_address_attachment_dict[traffic_ip_address] = unknown_attachment
            return unknown_attachment

        ip_address_attachment_dict[traffic_ip_address] = target_tgw_attachment
        return target_tgw_attachment
    except Exception as e:
        LOGGER.warning(e)
        return None


def _get_attachments(aws_site_bucket):
    LOGGER.debug("Reading attachments file from S3")
    s3_client = boto3.client("s3")
    object_key = "attachments.json"
    response = s3_client.get_object(Bucket=aws_site_bucket, Key=object_key)
    file_content = response["Body"].read()
    return json.loads(file_content)


def _send_notification(src_attachment, dest_attachment, capture_time, created_attachments, sns_message_count):
    if (src_attachment.get("attachment_arn") and dest_attachment.get("attachment_arn")) and (
            f"{src_attachment.get('attachment_arn')}-{dest_attachment.get('attachment_arn')}" not in created_attachments
    ):
        created_attachments.add(f"{src_attachment.get('attachment_arn')}-{dest_attachment.get('attachment_arn')}")
        if src_attachment.get("attachment_arn") == dest_attachment.get("attachment_arn"):
            LOGGER.debug(
                f"Skipping {src_attachment.get('src_attachment_arn')} [{dest_attachment.get('attachment_arn')}]. "
                f"Source and destination are the same attachment..."
            )
            return sns_message_count
        _publish_sns_message(src_attachment, dest_attachment, capture_time)
        sns_message_count += 1
    return sns_message_count


def _publish_sns_message(src_attachment, dest_attachment, capture_time):
    """
    Notifies subscribers of the route that was identified
    """
    route = {
        "start": capture_time,
        "src_address": src_attachment.get("address"),
        "src_port": src_attachment.get("port"),
        "src_attachment_name": src_attachment.get("attachment_name", 'Unknown'),
        "src_region": src_attachment.get("attachment_region", 'Unknown'),
        "src_account": src_attachment.get("attachment_resource_owner", 'Unknown'),
        "src_attachment_id": src_attachment.get("attachment_id", 'Unknown'),
        "dest_address": dest_attachment.get("address"),
        "dest_port": dest_attachment.get("port"),
        "dest_attachment_name": dest_attachment.get("attachment_name", 'Unknown'),
        "dest_region": dest_attachment.get("attachment_region", 'Unknown'),
        "dest_account": dest_attachment.get("attachment_resource_owner", 'Unknown'),
        "dest_attachment_id": dest_attachment.get("attachment_id", 'Unknown'),
    }

    LOGGER.info(f"Sending notification of route to SNS: {route}")
    sns_client = boto3.client("sns")
    try:
        response = sns_client.publish(TopicArn=os.environ.get("SNS_TOPIC_ARN"), Message=json.dumps(route))
        LOGGER.info(f"SNS topic publish response: {response}")
    except Exception as e:
        LOGGER.error(e)
        raise e


def _delete_processed_message_from_sqs(receipt_handle):
    sqs_client = boto3.client("sqs")
    # Delete received message from queue
    response = sqs_client.delete_message(QueueUrl=os.environ["SQS_QUEUE_URL"], ReceiptHandle=receipt_handle)

    LOGGER.debug(f"SQS response for receipt handle {receipt_handle}: {response}")
    LOGGER.info("SQS message deleted")
