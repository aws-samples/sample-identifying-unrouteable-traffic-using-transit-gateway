"""
This Module defines the root of all CDK based infrastructure
for the Blackhole Capture project.
"""

import aws_cdk as cdk
from aws_cdk import Tags
from environments import NETWORK_ENV, LOGGING_ENV, MONITORING_ENV, AUDIT_ENV
import stacks.subscribers as subscribers
from stacks.vpc_flow_logs_processor_stack import VpcFlowLogsProcessor
from stacks.vpc_flow_logs_bucket_stack import VpcFlowLogsBucket
from stacks.blackhole_vpc_stack import BlackholeVpc
from stacks.attachment_cidr_collector_stack import AttachmentCidrCollector
from stacks.cross_account_config_role import CrossAccountConfigRole


def validate_context(cdk_context):
    required_fields = ['flowLogsBucketName', 'configAggregatorId', 'supportedRegions', 'regionalCidrs']
    for field in required_fields:
        if not cdk_context.get(field):
            raise ValueError(f"Required context field '{field}' is missing")


app = cdk.App()

_environments = {
    "prod": {
        "auditing": AUDIT_ENV,
        "networking": NETWORK_ENV,
        "logging": LOGGING_ENV,
        "monitoring": MONITORING_ENV
    }
}


_environment = app.node.try_get_context("environment")
context = app.node.try_get_context(_environment)
validate_context(context)

context_environment = _environments.get(_environment)
flow_logs_bucket_name = context.get("flowLogsBucketName")
config_aggregator_id = context.get("configAggregatorId")
regional_cidrs = context.get('regionalCidrs')
supported_regions = context.get('supportedRegions')


Tags.of(app).add("Project", "BlackholeCapture")
Tags.of(app).add("Environment", _environment or "unknown")
Tags.of(app).add("ManagedBy", "CDK")

attachment_cidr_collector_stack = AttachmentCidrCollector(
    app,
    "blackhole-capture-attachment-cidr-collector-stack",
    audit_account_id=context_environment.get('auditing').account,
    flow_logs_bucket_name=flow_logs_bucket_name,
    env=context_environment.get("networking")
)

cross_account_config_role_stack = CrossAccountConfigRole(
    app,
    "blackhole-capture-cross-account-config-role-stack",
    networking_account_id=context_environment.get('networking').account,
    config_aggregator_id=config_aggregator_id,
    env=context_environment.get("auditing")
)
# Processes flow logs bucket and sends a notification to an SNS topic for each discovered route
processor_stack = VpcFlowLogsProcessor(
    app, "blackhole-capture-vpc-flow-logs-processor-stack",
    logging_account_id=context_environment.get('logging').account,
    flow_logs_bucket_name=flow_logs_bucket_name,
    regional_cidrs=regional_cidrs,
    env=context_environment.get("monitoring")
)
for stack in subscribers.stacks(app, context_environment.get("monitoring")):
    processor_stack.add_lambda_subscription(stack.get_subscription())

logging_stack = VpcFlowLogsBucket(
    app,
    "blackhole-capture-vpc-flow-logs-bucket-stack",
    network_account_id=context_environment.get('networking').account,
    monitoring_account_id=context_environment.get('monitoring').account,
    notification_lambda=processor_stack.get_bucket_event_notification_lambda(),
    flow_logs_bucket_name=flow_logs_bucket_name,
    env=context_environment.get("logging"),
)

logging_stack.add_dependency(processor_stack)

attachment_cidr_collector_stack.add_dependency(cross_account_config_role_stack)

stacks = []
for region in supported_regions:
    vpc_stack = BlackholeVpc(
        app,
        f"blackhole-capture-vpc-{region}-stack",
        vpc_cidr="172.18.0.0/28",
        flow_logs_bucket_name=flow_logs_bucket_name,
        env=cdk.Environment(account=context_environment.get("networking").account, region=region),
    )
    vpc_stack.add_dependency(logging_stack)
    stacks.append(vpc_stack)

app.synth()