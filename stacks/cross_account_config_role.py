from aws_cdk import Stack
from constructs import Construct
from aws_cdk import (
    aws_iam as iam,
)

import sys
import json

sys.path.append("..")


class CrossAccountConfigRole(Stack):
    def __init__(self, scope: Construct, construct_id: str, networking_account_id: str, config_aggregator_id: str, **kwargs):
        super().__init__(scope, construct_id, **kwargs)

        aggregator_arn = self.format_arn(
            service="config",
            resource="config-aggregator",
            resource_name=config_aggregator_id
        )
        
        networking_role_arn = self.format_arn(
            service="iam",
            region="",
            resource="role",
            resource_name="blackhole-capture-attachment-cidr-collector-role",
            account=networking_account_id
        )
        
        self.cross_account_config_role = iam.Role(
            self,
            "blackhole-capture-cross-account-config-role",
            role_name="blackhole-capture-cross-account-config-role",
            assumed_by=iam.ArnPrincipal(networking_role_arn),
            description="Role for Lambda in networking account to access AWS Config in auditing account",
        )

        self.cross_account_config_role.add_to_policy(
            iam.PolicyStatement(
                actions=[
                    "config:SelectAggregateResourceConfig"
                ],
                resources=[aggregator_arn]
            )
        )
