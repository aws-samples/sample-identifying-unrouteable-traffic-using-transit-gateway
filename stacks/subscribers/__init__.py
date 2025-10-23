import aws_cdk
from constructs import Construct
from aws_cdk import (
    aws_lambda as _lambda,
    aws_dynamodb as dynamodb,
    aws_iam as iam,
    Duration,
    Stack,
    CfnTag,
    Environment
)
import sys
import json

sys.path.append("../../..")

class SlackNotificationSubscription(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)
        dynamodb_table_name = "slack-notifications-sent"

        _environment = self.node.try_get_context("environment")
        context = self.node.try_get_context(_environment)

        self.slack_notification_dynamodb = dynamodb.Table(
            self,
            "slack_notification_dynamodb",
            table_name=dynamodb_table_name,
            read_capacity=1,
            write_capacity=1,
            billing_mode=dynamodb.BillingMode.PROVISIONED,
            removal_policy=aws_cdk.RemovalPolicy.DESTROY,
            partition_key={"name": "pk", "type": dynamodb.AttributeType.STRING},
            sort_key={"name": "sk", "type": dynamodb.AttributeType.STRING},
            time_to_live_attribute="ttl",
        )

        self.slack_notification_lambda = _lambda.Function(
            self,
            "slack_notification_lambda",
            runtime=_lambda.Runtime.PYTHON_3_9,
            architecture=_lambda.Architecture.ARM_64,
            function_name="blackhole-capture-slack-notification",
            handler="slack_notification_subscription.handler",
            description="Lambda function that subscribes to Blackhole Capture events and notifies a Slack channel",
            timeout=Duration.minutes(1),
            code=_lambda.Code.from_asset("functions/", exclude=["**", "!slack_notification_subscription.py"]),
            environment={
                "SLACK_HOOK_URL_SECRET_KEY": "BLACKHOLE-CAPTURE-SLACK-WEBHOOK-URL",
                "DYNAMODB_TABLE_NAME": dynamodb_table_name
            },
        )
        self.slack_notification_lambda.add_to_role_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["secretsmanager:GetSecretValue"],
                resources=[
                    f"arn:aws:secretsmanager:{self.region}:{self.account}:secret:BLACKHOLE-CAPTURE-SLACK-WEBHOOK-URL-*"
                ],
            )
        )

        self.slack_notification_lambda.add_to_role_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["dynamodb:Query", "dynamodb:PutItem"],
                resources=[self.slack_notification_dynamodb.table_arn],
            )
        )

    def get_subscription(self):
        return self.slack_notification_lambda


def stacks(scope: Construct, env: Environment) -> list[Stack]:
    return [
        SlackNotificationSubscription(scope, "slack-notification-subscription-stack", env=env),
    ]
