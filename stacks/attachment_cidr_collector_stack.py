from aws_cdk import Stack
from constructs import Construct
from aws_cdk import (
    aws_lambda as lambda_,
    aws_events as events,
    aws_events_targets as targets,
    aws_iam as iam,
    Duration,
)

import sys
import json

sys.path.append("..")


class AttachmentCidrCollector(Stack):
    def __init__(self, scope: Construct, construct_id: str, audit_account_id: str, flow_logs_bucket_name:str, **kwargs):
        super().__init__(scope, construct_id, **kwargs)
        
        cross_account_role_arn = self.format_arn(
            service="iam",
            region="",  # IAM is global
            resource="role", 
            resource_name="blackhole-capture-cross-account-config-role",
            account=audit_account_id
        )
        
        # Create a named IAM role for the Lambda
        self.collector_role = iam.Role(
            self,
            "blackhole-capture-attachment-cidr-collector-role",
            role_name="blackhole-capture-attachment-cidr-collector-role",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            description="Role for the Attachment CIDR Collector Lambda"
        )

        # Add basic Lambda execution permissions
        self.collector_role.add_managed_policy(
            iam.ManagedPolicy.from_aws_managed_policy_name("service-role/AWSLambdaBasicExecutionRole")
        )

        # Allow Lambda to assume the cross-account role
        self.collector_role.add_to_policy(
            iam.PolicyStatement(
                actions=["sts:AssumeRole"],
                resources=[cross_account_role_arn]
            )
        )

        self.collector_role.add_to_policy(
            iam.PolicyStatement(
                actions=["ec2:DescribeTransitGatewayAttachments"],
                resources=[self.format_arn(
                service="ec2",
                region=self.region,
                resource="transit-gateway-attachment", 
                resource_name="*",
                account=self.account
                )]
            )
        )

        self.collector_role.add_to_policy(
            iam.PolicyStatement(
                actions=["organizations:DescribeAccount"],
                resources=[f"arn:aws:organizations::*:account/o-*/*"],
                conditions={
                    "StringEquals": {
                        "aws:PrincipalOrgID": "${aws:PrincipalOrgID}"
                    }
                }
            )
        )

        flow_logs_bucket_arn = self.format_arn(
            service="s3",
            region="",  # S3 is global
            account="",
            resource=f"{flow_logs_bucket_name}/*"
        )
        
        self.collector_role.add_to_policy(
            iam.PolicyStatement(
                actions=["s3:PutObject"],
                resources=[flow_logs_bucket_arn]
            )
        )

        self.attachment_cidr_collector = lambda_.Function(
            self,
            "attachment-cidr-collector-lambda",
            runtime=lambda_.Runtime.PYTHON_3_9,
            architecture=lambda_.Architecture.ARM_64,
            function_name="blackhole-capture-attachment-cidr-collector",
            handler="attachment_cidr_collector.handler",
            description="Lambda function that used to collect CIDRs from attachments in the auditing account",
            code=lambda_.Code.from_asset("functions/", exclude=["**", "!attachment_cidr_collector.py"]),
            timeout=Duration.minutes(5),
            memory_size=1024,
            environment={
                "CROSS_ACCOUNT_ROLE_ARN": cross_account_role_arn,
                "FLOW_LOGS_BUCKET_NAME": flow_logs_bucket_name,
            },
            role=self.collector_role
        )

        # Create a rule to trigger every 4 hours
        rule = events.Rule(
            self,
            "attachment-cidr-collector-lambda-schedule-rule",
            schedule=events.Schedule.rate(Duration.hours(4)),
        )
        rule.add_target(targets.LambdaFunction(self.attachment_cidr_collector))