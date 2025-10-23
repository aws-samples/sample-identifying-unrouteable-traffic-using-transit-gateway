import logging
import boto3
import os
import json
from collections import defaultdict

LOGGER = logging.getLogger()
LOGGER.setLevel(os.getenv("LOG_LEVEL", logging.INFO))


def handler(event, context):
    LOGGER.info(f"Event received: {event}")
    role_arn = os.environ["CROSS_ACCOUNT_ROLE_ARN"]

    aggregator_name = "aws-controltower-GuardrailsComplianceAggregator"
    expression = (
        "SELECT accountId, awsRegion, resourceId, configuration.cidrBlockAssociationSet "
        "WHERE resourceType = 'AWS::EC2::VPC'"
    )

    sts = boto3.client("sts")
    creds = sts.assume_role(
        RoleArn=role_arn,
        RoleSessionName="ConfigLambdaSession"
    )["Credentials"]

    config = boto3.client(
        "config",
        region_name="us-east-2",
        aws_access_key_id=creds["AccessKeyId"],
        aws_secret_access_key=creds["SecretAccessKey"],
        aws_session_token=creds["SessionToken"]
    )

    results = []
    paginator = config.get_paginator("select_aggregate_resource_config")
    for page in paginator.paginate(ConfigurationAggregatorName=aggregator_name,Expression=expression):
        results.extend(page["Results"])
    # Group by region
    grouped_by_region = defaultdict(list)
    for result_str in results:
        record = json.loads(result_str)
        region = record.get("awsRegion")
        grouped_by_region[region].append(record)

    attachments = {}
    for region, records in grouped_by_region.items():
        attachment_region_map = {}
        ec2 = boto3.client(
            "ec2",
            region_name=region,
        )
        for record in records:
            vpc_id = record["resourceId"]
            cidr_block_associations = record.get("configuration", {}).get("cidrBlockAssociationSet")
            if not cidr_block_associations:
                LOGGER.warning(f"No CIDR block associations found for VPC {vpc_id} in region {region}.")
                continue
            response = ec2.describe_transit_gateway_attachments(
                Filters=[
                    {"Name": "resource-id", "Values": [vpc_id]},
                    {"Name": "resource-type", "Values": ["vpc"]}
                ]
            )
            attachments_response = response.get("TransitGatewayAttachments", None)
            if attachments_response:
                found_attachment = attachments_response[0]
                attachment_id = found_attachment["TransitGatewayAttachmentId"] if found_attachment else None

                if not attachment_id:
                    LOGGER.warning(f"No attachment found for VPC {vpc_id} in region {region}.")
                    continue
                if attachment_region_map.get(attachment_id):
                    attachment_details = attachment_region_map[attachment_id]
                    for cidr_block_association in cidr_block_associations:
                        cidr_block = cidr_block_association['cidrBlock']
                        if cidr_block not in attachment_details["cidrs"]:
                            attachment_details["cidrs"].append(cidr_block)
                else:
                    tags = found_attachment.get("Tags", [])
                    attachment_resource_owner = found_attachment.get('ResourceOwnerId')
                    attachment_name = next((tag["Value"] for tag in tags if tag["Key"] == "Name"), None)

                    if attachment_name is None:
                        if not attachment_resource_owner:
                            LOGGER.warning(f"Attachment {attachment_id} in region {region} has no resource owner or name tag.")
                            attachment_name = attachment_id
                        else:
                            # Get attachment name from org account tags
                            org_client = boto3.client("organizations")
                            response = org_client.describe_account(AccountId=attachment_resource_owner)
                            account_name = response["Account"]["Name"]
                            attachment_name = account_name

                    attachment_arn = f"arn:aws:ec2:{region}:{attachment_resource_owner}:transit-gateway-attachment/{attachment_id}"
                    cidrs = []
                    for cidr_block_association in cidr_block_associations:
                        cidrs.append(cidr_block_association['cidrBlock'])
                    attachment_details = {
                        "attachment_id": attachment_id,
                        "attachment_name": attachment_name,
                        "attachment_arn": attachment_arn,
                        "attachment_region": region,
                        "attachment_resource_owner": attachment_resource_owner,
                        "resource_type": "vpc",
                        "cidrs": cidrs
                    }

                    attachment_region_map[attachment_id] = attachment_details
        attachments[region] = attachment_region_map

    flow_logs_bucket_name = os.environ["FLOW_LOGS_BUCKET_NAME"]

    LOGGER.info(attachments)
    s3 = boto3.client("s3")
    attachments_output_key = f"attachments.json"
    s3.put_object(
        Bucket=flow_logs_bucket_name,
        Key=attachments_output_key,
        Body=json.dumps(attachments, indent=2),
        ContentType="application/json"
    )

    LOGGER.info(f"Wrote output to s3://{flow_logs_bucket_name}/{attachments_output_key}")
