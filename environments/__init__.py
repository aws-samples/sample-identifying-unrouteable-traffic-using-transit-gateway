import aws_cdk as cdk

##
# ENVIRONMENTS
#
AUDIT_ENV = cdk.Environment(
    account="012345678901",
    region="us-east-2",
)
NETWORK_ENV = cdk.Environment(
    account="012345678902",
    region="us-east-2",
)
LOGGING_ENV = cdk.Environment(
    account="012345678903",
    region="us-east-2",
)
MONITORING_ENV = cdk.Environment(
    account="012345678904",
    region="us-east-2"
)