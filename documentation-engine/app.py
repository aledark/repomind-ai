import os

import aws_cdk as cdk

from infrastructure.stack import DocumentationStack


app = cdk.App()
DocumentationStack(
    app,
    "RepoMindDocumentation",
    env=cdk.Environment(
        account=os.environ.get("CDK_DEFAULT_ACCOUNT"),
        region=app.node.try_get_context("region") or "us-east-1",
    ),
)
app.synth()
