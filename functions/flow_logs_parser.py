import logging
import boto3
import os
import awswrangler as wr
import urllib.parse
import json

LOGGER = logging.getLogger()
LOGGER.setLevel(os.getenv("LOG_LEVEL", logging.INFO))

REGION_MAP = {
    "useast2": "us-east-2",
    "uswest2": "us-west-2",
    "useast1": "us-east-1",
    "eucentral1": "eu-central-1",
    "euwest1": "eu-west-1",
}


def handler(event, context):
    LOGGER.info(f"Event received: {event}")
    LOGGER.info("Parsing flow logs...")

    captured_traffic = _parse_flow_log_events(event)
    if captured_traffic is None:
        LOGGER.warning("No captured traffic found.")
        return

    source_dest_map = {}
    for index, traffic in captured_traffic.iterrows():

        packet_info = {
            "src_address": traffic["srcaddr"],
            "dest_address": traffic["dstaddr"],
            "src_port": traffic["srcport"],
            "dest_port": traffic["dstport"],
            "start": traffic["start"],
        }
        if packet_info.get("src_address") and packet_info.get("dest_address"):
            map_key = f"{packet_info.get('src_address')}-{packet_info.get('dest_address')}"
            source_dest_map[map_key] = packet_info

    if len(source_dest_map) == 0:
        LOGGER.info("No source and destination address found in packets.")
    else:
        LOGGER.info(f"Captured {len(source_dest_map)} unique source-destination routes")
        n = len(source_dest_map) % 1000  # Only deliver messages 1000 routes at a time
        data_list = list(source_dest_map.values())
        tuple_chunks = [data_list[i : i + n] for i in range(0, len(data_list), n)]
        LOGGER.info(f"Number of message to sent to SQS: {len(tuple_chunks)}")

        for chunk in tuple_chunks:
            _send_sqs_message(chunk)

    LOGGER.info("Flow log parsing complete!")


def _parse_flow_log_events(event):
    bucket_name = event["Records"][0]["s3"]["bucket"]["name"]
    object_key = urllib.parse.unquote_plus(event["Records"][0]["s3"]["object"]["key"], encoding="utf-8")
    if not object_key.endswith("parquet"):
        LOGGER.info(f"Object {object_key} is not a parquet file. Skipping.")
        return None
    LOGGER.debug(f"Loading {object_key} results from {bucket_name}")
    s3_path = f"s3://{bucket_name}/{object_key}"
    try:
        df = wr.s3.read_parquet(path=s3_path, dataset=False)
        return df.replace("-", "", regex=True)
    except Exception as e:
        LOGGER.error(e)
        raise e


def _send_sqs_message(chunk: list):
    sqs = boto3.client("sqs")
    queue_url = os.environ.get("SQS_QUEUE_URL")
    response = sqs.send_message(QueueUrl=queue_url, MessageBody=json.dumps(chunk))
    LOGGER.debug(f"SQS Send message response {response}")
