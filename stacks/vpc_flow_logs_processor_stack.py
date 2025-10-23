from aws_cdk import Stack
from constructs import Construct
from aws_cdk import (
    aws_lambda as lambda_,
    aws_lambda_event_sources as event_sources,
    aws_sqs as sqs,
    aws_sns as sns,
    aws_iam as iam,
    aws_sns_subscriptions as sub,
    Duration,
    Environment
)

import sys
import json

sys.path.append("..")


class VpcFlowLogsProcessor(Stack):
    def __init__(self, scope: Construct, construct_id: str, logging_account_id: str, flow_logs_bucket_name: str,
                 regional_cidrs: dict, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        flow_logs_processor_queue = sqs.Queue(
            self,
            "blackhole-capture-flow-log-processor-queue",
            queue_name="blackhole-capture-flow-log-processor-queue",
            visibility_timeout=Duration.minutes(5),
            retention_period=Duration.days(1),
        )

        self.blackhole_capture_notifications_topic = sns.Topic(
            self,
            "blackhole-capture-notifications",
            topic_name="blackhole-capture-notifications",
            display_name="blackhole-capture-notifications",
        )

        self.flow_logs_parser_lambda = lambda_.Function(
            self,
            "flow_logs_parser_lambda",
            runtime=lambda_.Runtime.PYTHON_3_9,
            architecture=lambda_.Architecture.ARM_64,
            function_name="blackhole-capture-flow-logs-parser",
            handler="flow_logs_parser.handler",
            description="Lambda function that is triggered when new flow log data is written to S3",
            timeout=Duration.minutes(1),
            memory_size=1024,
            code=lambda_.Code.from_asset(
                "functions/", exclude=["**", "!flow_logs_parser.py"]
            ),
            environment={
                "SQS_QUEUE_URL": flow_logs_processor_queue.queue_url,
            },
            layers=[
                lambda_.LayerVersion.from_layer_version_arn(
                    self,
                    "aws-data-wrangler-lambda-layer",
                    layer_version_arn=f"arn:aws:lambda:{self.region}:336392948345:layer:AWSSDKPandas-Python39-Arm64:1",
                )
            ],
        )

        self.flow_logs_parser_lambda.add_to_role_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["sqs:SendMessage"],
                resources=[f"{flow_logs_processor_queue.queue_arn}"],
            )
        )
        self.flow_logs_parser_lambda.add_to_role_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["s3:ListBucket"],
                resources=[f"arn:aws:s3:::{flow_logs_bucket_name}"],
            )
        )
        self.flow_logs_parser_lambda.add_to_role_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["s3:GetObject"],
                resources=[f"arn:aws:s3:::{flow_logs_bucket_name}/*"],
            )
        )

        lambda_.CfnPermission(
            self,
            "cross-account-add-lambda-permission",
            action="lambda:InvokeFunction",
            function_name=self.flow_logs_parser_lambda.function_name,
            principal="s3.amazonaws.com",
            source_account=logging_account_id,
            source_arn=f"arn:aws:s3:::{flow_logs_bucket_name}",
        )

        self.ip_address_tgw_attachment_mapper = lambda_.Function(
            self,
            "ip_address_tgw_attachment_mapper",
            runtime=lambda_.Runtime.PYTHON_3_9,
            architecture=lambda_.Architecture.ARM_64,
            function_name="blackhole-capture-ip-address-tgw-attachment-mapper",
            handler="ip_address_tgw_attachment_mapper.handler",
            description="Lambda function that maps IP address to TGW attachment",
            timeout=Duration.minutes(5),
            memory_size=256,
            code=lambda_.Code.from_asset(
                "functions/", exclude=["**", "!ip_address_tgw_attachment_mapper.py"]
            ),
            environment={
                "SQS_QUEUE_URL": flow_logs_processor_queue.queue_url,
                "SNS_TOPIC_ARN": self.blackhole_capture_notifications_topic.topic_arn,
                "FLOW_LOGS_BUCKET": flow_logs_bucket_name,
                "REGIONAL_CIDRS": json.dumps(regional_cidrs)
            },
        )

        self.ip_address_tgw_attachment_mapper.add_to_role_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["sns:Publish"],
                resources=[f"{self.blackhole_capture_notifications_topic.topic_arn}"],
            )
        )

        self.ip_address_tgw_attachment_mapper.add_to_role_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["s3:GetObject"],
                resources=[f"arn:aws:s3:::{flow_logs_bucket_name}/*"],
            )
        )

        self.ip_address_tgw_attachment_mapper.add_to_role_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["s3:ListBucket"],
                resources=[f"arn:aws:s3:::{flow_logs_bucket_name}"],
            )
        )

        self.ip_address_tgw_attachment_mapper.add_event_source(
            event_sources.SqsEventSource(flow_logs_processor_queue)
        )

    def get_bucket_event_notification_lambda(self):
        return self.flow_logs_parser_lambda

    def add_lambda_subscription(self, lambda_subscription):
        self.blackhole_capture_notifications_topic.add_subscription(
            sub.LambdaSubscription(lambda_subscription)
        )
