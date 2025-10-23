from aws_cdk import Stack, Tags
from constructs import Construct
from aws_cdk import CfnTag, aws_ec2 as ec2, aws_ssm as ssm

# For available fields see https://docs.aws.amazon.com/vpc/latest/tgw/tgw-flow-logs.html#flow-log-records
FLOW_LOG_FORMAT = (
    "${srcaddr} "
    "${dstaddr} "
    "${srcport} "
    "${dstport} "
    "${start}"
)


class BlackholeVpc(Stack):
    def __init__(
            self,
            scope: Construct,
            construct_id: str,
            vpc_cidr: str,
            flow_logs_bucket_name: str,
            **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)
        self.vpc = ec2.Vpc(
            self,
            f"blackhole-capture-vpc-{self.region}",
            ip_addresses=ec2.IpAddresses.cidr(vpc_cidr),
            vpc_name="blackhole-capture",
            enable_dns_hostnames=True,
            enable_dns_support=True,
            max_azs=1,
            subnet_configuration=[
                ec2.SubnetConfiguration(
                    subnet_type=ec2.SubnetType.PRIVATE_ISOLATED,
                    name="blackhole-capture",
                    cidr_mask=int(vpc_cidr.split("/")[1]),
                )
            ],
        )
        # Apply consistent VPC-level tagging
        Tags.of(self.vpc).add("Name", f"blackhole-capture-vpc-{self.region}")
        Tags.of(self.vpc).add("Purpose", "BlackholeTrafficCapture")
        Tags.of(self.vpc).add("TargetCIDR", "10.192.0.0/10")  # This CIDR range is for any traffic going to the Cloud
        subnet_ids = self.vpc.select_subnets(subnet_type=ec2.SubnetType.PRIVATE_ISOLATED).subnet_ids

        transit_gateway_id = self._get_transit_gateway_id()
        self.transit_gateway_attachment = ec2.CfnTransitGatewayAttachment(
            self,
            f"blackhole-{self.region}-transit-gateway-attachment",
            subnet_ids=subnet_ids,
            transit_gateway_id=transit_gateway_id,
            vpc_id=self.vpc.vpc_id,
            tags=[
                CfnTag(key="Name", value=f"Blackhole-VPC")
            ],
        )

        flow_log = ec2.CfnFlowLog(
            self,
            f"blackhole-{self.region}-flow-logs",
            resource_id=self.transit_gateway_attachment.ref,
            resource_type="TransitGatewayAttachment",
            destination_options={
                "FileFormat": "parquet",
                "PerHourPartition": True,
                "HiveCompatiblePartitions": False,
            },
            log_destination_type="s3",
            log_destination=f"arn:aws:s3:::{flow_logs_bucket_name}",
            log_format=FLOW_LOG_FORMAT,
            max_aggregation_interval=60,
            tags=[
                CfnTag(key="Name", value=f"Blackhole-FlowLogs")
            ],
        )

    def _get_transit_gateway_id(self):
        return ssm.StringParameter.value_for_string_parameter(self, "TGW-ID")
