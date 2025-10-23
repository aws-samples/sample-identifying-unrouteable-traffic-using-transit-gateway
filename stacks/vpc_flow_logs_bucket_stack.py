from aws_cdk import Stack, Duration
from constructs import Construct
import time
from aws_cdk import (
    aws_s3 as s3,
    aws_iam as iam,
    aws_lambda as lambda_,
    custom_resources as custom_resources,
)
import sys

sys.path.append("..")


class VpcFlowLogsBucket(Stack):
    """
    Creates a bucket to store the VPC flow logs and grants write access to the NETWORK_ENV account
    """

    def __init__(
            self,
            scope: Construct,
            construct_id: str,
            notification_lambda: lambda_.Function,
            network_account_id: str,
            monitoring_account_id: str,
            flow_logs_bucket_name: str,
            **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        self.bucket = s3.Bucket(
            self,
            "vpc-flow-logs-s3-bucket",
            bucket_name=flow_logs_bucket_name,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            versioned=False,
            object_ownership=s3.ObjectOwnership.BUCKET_OWNER_ENFORCED,
            access_control=s3.BucketAccessControl.BUCKET_OWNER_FULL_CONTROL,
            intelligent_tiering_configurations=[
                s3.IntelligentTieringConfiguration(
                    name="flow-logs-intelligent-tiering",
                    archive_access_tier_time=Duration.days(90),
                    deep_archive_access_tier_time=Duration.days(365),
                )
            ],
            lifecycle_rules=[
                s3.LifecycleRule(
                    id="flow-logs-lifecycle-rule",
                    expiration=Duration.days(2555),
                    abort_incomplete_multipart_upload_after=Duration.days(7)
                )
            ],
        )

        # Use CDK's format_arn() for cross-account IAM role ARN
        collector_role_arn = self.format_arn(
            service="iam",
            region="",  # IAM is global
            resource="role",
            resource_name="blackhole-capture-attachment-cidr-collector-role",
            account=network_account_id
        )
        
        self.bucket.add_to_resource_policy(
            permission=iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                principals=[iam.ArnPrincipal(collector_role_arn)],
                actions=["s3:PutObject"],
                resources=[f"{self.bucket.bucket_arn}/*"],
            )
        )

        self.bucket.add_to_resource_policy(
            permission=iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                principals=[
                    iam.ServicePrincipal("delivery.logs.amazonaws.com"),
                ],
                actions=["s3:PutObject", "s3:GetBucketAcl", "s3:ListBucket"],
                resources=[f"{self.bucket.bucket_arn}", f"{self.bucket.bucket_arn}/*"],
                conditions={"StringEquals": {"aws:SourceAccount": network_account_id}},
            )
        )

        self.bucket.add_to_resource_policy(
            permission=iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                principals=[iam.AccountPrincipal(monitoring_account_id)],
                actions=["s3:GetObject"],
                resources=[f"{self.bucket.bucket_arn}/*"],
            )
        )

        self.bucket.add_to_resource_policy(
            permission=iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                principals=[iam.AccountPrincipal(monitoring_account_id)],
                actions=["s3:ListBucket"],
                resources=[f"{self.bucket.bucket_arn}"],
            )
        )

        self.add_bucket_event_notification(notification_lambda)

    def add_bucket_event_notification(self, notification_lambda: lambda_.Function):
        custom_resources.AwsCustomResource(
            self,
            "update-s3-bucket-event-notifications",
            on_create=custom_resources.AwsSdkCall(
                service="S3",
                action="putBucketNotificationConfiguration",
                parameters={
                    "Bucket": self.bucket.bucket_name,
                    "NotificationConfiguration": {
                        "LambdaFunctionConfigurations": [
                            {
                                "Events": ["s3:ObjectCreated:*"],
                                "LambdaFunctionArn": notification_lambda.function_arn,
                                "Filter": {
                                    "Key": {
                                        "FilterRules": [
                                            {
                                                "Name": "suffix",
                                                "Value": ".parquet"
                                            }
                                        ]
                                    }
                                }
                            }
                        ]
                    },
                },
                physical_resource_id=custom_resources.PhysicalResourceId.of(
                    str(time.time())
                ),
            ),
            on_update=custom_resources.AwsSdkCall(
                service="S3",
                action="putBucketNotificationConfiguration",
                parameters={
                    "Bucket": self.bucket.bucket_name,
                    "NotificationConfiguration": {
                        "LambdaFunctionConfigurations": [
                            {
                                "Events": ["s3:ObjectCreated:*"],
                                "LambdaFunctionArn": notification_lambda.function_arn,
                                "Filter": {
                                    "Key": {
                                        "FilterRules": [
                                            {
                                                "Name": "suffix",
                                                "Value": ".parquet"
                                            }
                                        ]
                                    }
                                }
                            }
                        ]
                    },
                },
                physical_resource_id=custom_resources.PhysicalResourceId.of(
                    str(time.time())
                ),
            ),
            policy=custom_resources.AwsCustomResourcePolicy.from_statements(
                statements=[
                    iam.PolicyStatement(
                        actions=["S3:PutBucketNotification"],
                        resources=[self.bucket.bucket_arn],
                    ),
                ]
            ),
        )
