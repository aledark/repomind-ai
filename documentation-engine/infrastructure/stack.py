import json
from pathlib import Path

from aws_cdk import (
    ArnFormat,
    CfnOutput,
    Duration,
    RemovalPolicy,
    Stack,
    aws_dynamodb as dynamodb,
    aws_iam as iam,
    aws_lambda as lambda_,
    aws_logs as logs,
    aws_s3 as s3,
    aws_scheduler as scheduler,
    aws_secretsmanager as secretsmanager,
)
from constructs import Construct


class DocumentationStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs):
        super().__init__(scope, construct_id, **kwargs)

        organization = self.node.try_get_context("organization")
        repositories = self.node.try_get_context("repositories")
        if isinstance(repositories, str):
            repositories = [name.strip() for name in repositories.split(",")]
        engine_repository = self.node.try_get_context("engine_repository")
        if not organization or not isinstance(organization, str):
            raise ValueError("organization must be a non-empty GitHub organization")
        if not isinstance(repositories, list) or not repositories or not all(
            isinstance(name, str) and name and "/" not in name
            for name in repositories
        ):
            raise ValueError("repositories must be an explicit list of repository names")
        if not engine_repository or engine_repository.lower() in [name.lower() for name in repositories]:
            raise ValueError("repositories must exclude the Documentation Engine")

        limits = {}
        for key in ("max_files", "max_file_bytes", "max_context_bytes", "max_output_tokens"):
            value = self.node.try_get_context(key)
            if isinstance(value, bool) or not str(value).isdigit() or int(value) <= 0:
                raise ValueError(f"{key} must be a positive integer")
            limits[key.upper()] = str(value)

        enabled = self.node.try_get_context("schedule_enabled")
        if str(enabled).lower() not in ("true", "false"):
            raise ValueError("schedule_enabled must be true or false")
        enabled = str(enabled).lower() == "true"
        if enabled and organization == "YOUR_GITHUB_ORGANIZATION":
            raise ValueError("Set organization before enabling the schedule")

        bucket_name = self.node.try_get_context("documentation_bucket_name")
        if not isinstance(bucket_name, str) or not bucket_name.strip() or bucket_name == "YOUR_DOCUMENTATION_BUCKET":
            raise ValueError("Set documentation_bucket_name to an existing S3 bucket using -c documentation_bucket_name=YOUR_BUCKET_NAME")

        table = dynamodb.Table(
            self,
            "Repositories",
            table_name="repomind-repositories",
            partition_key=dynamodb.Attribute(
                name="repository_id", type=dynamodb.AttributeType.STRING
            ),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            removal_policy=RemovalPolicy.RETAIN,
        )
        bucket = s3.Bucket.from_bucket_name(
            self,
            "Documentation",
            bucket_name,
        )
        secret = secretsmanager.Secret.from_secret_name_v2(
            self, "GitHubSecret", self.node.try_get_context("secret_name")
        )
        log_group = logs.LogGroup(
            self,
            "ProcessorLogs",
            retention=logs.RetentionDays.ONE_WEEK,
            removal_policy=RemovalPolicy.DESTROY,
        )
        model_id = self.node.try_get_context("model_id")
        model_arn = model_id if model_id.startswith("arn:") else self.format_arn(
            service="bedrock",
            account="",
            resource="foundation-model",
            resource_name=model_id,
            arn_format=ArnFormat.SLASH_RESOURCE_NAME,
        )
        processor_role = iam.Role(
            self, "ProcessorRole",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
        )
        processor_role.add_to_policy(iam.PolicyStatement(
            actions=["logs:CreateLogStream", "logs:PutLogEvents"],
            resources=[log_group.log_group_arn],
        ))
        function = lambda_.Function(
            self,
            "Processor",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="handler.lambda_handler",
            code=lambda_.Code.from_asset(
                str(Path(__file__).resolve().parents[1] / "src"),
                exclude=["__pycache__", "*.pyc"],
            ),
            memory_size=512,
            timeout=Duration.seconds(300),
            log_group=log_group,
            role=processor_role,
            environment={
                "GITHUB_ORGANIZATION": organization,
                "GITHUB_REPOSITORIES": json.dumps(repositories),
                "ENGINE_REPOSITORY": engine_repository,
                "GITHUB_SECRET_NAME": secret.secret_name,
                "REPOSITORIES_TABLE": table.table_name,
                "DOCUMENTATION_BUCKET": bucket.bucket_name,
                "BEDROCK_MODEL_ID": model_id,
                **limits,
            },
        )
        function.add_to_role_policy(iam.PolicyStatement(
            actions=["secretsmanager:GetSecretValue"],
            resources=[f"{secret.secret_arn}-??????"],
        ))
        function.add_to_role_policy(iam.PolicyStatement(
            actions=["dynamodb:GetItem", "dynamodb:UpdateItem"],
            resources=[table.table_arn],
        ))
        function.add_to_role_policy(iam.PolicyStatement(
            actions=["s3:PutObject"],
            resources=[bucket.arn_for_objects(f"repositories/{organization}/{name}/README.md")
                       for name in repositories],
        ))
        function.add_to_role_policy(iam.PolicyStatement(
            actions=["bedrock:InvokeModel"], resources=[model_arn],
        ))
        schedule_name = "repomind-documentation-daily"
        schedule_arn = self.format_arn(
            service="scheduler", resource="schedule",
            resource_name=f"default/{schedule_name}",
            arn_format=ArnFormat.SLASH_RESOURCE_NAME,
        )
        scheduler_role = iam.Role(
            self,
            "SchedulerRole",
            assumed_by=iam.ServicePrincipal(
                "scheduler.amazonaws.com",
                conditions={
                    "StringEquals": {"aws:SourceAccount": self.account},
                    "ArnEquals": {"aws:SourceArn": self.format_arn(
                        service="scheduler", resource="schedule-group",
                        resource_name="default", arn_format=ArnFormat.SLASH_RESOURCE_NAME,
                    )},
                },
            ),
        )
        scheduler_role.add_to_policy(iam.PolicyStatement(
            actions=["lambda:InvokeFunction"], resources=[function.function_arn],
        ))
        scheduler.CfnSchedule(
            self,
            "DailySchedule",
            name=schedule_name,
            group_name="default",
            schedule_expression=self.node.try_get_context("schedule_expression"),
            schedule_expression_timezone=self.node.try_get_context("schedule_timezone"),
            state="ENABLED" if enabled else "DISABLED",
            flexible_time_window=scheduler.CfnSchedule.FlexibleTimeWindowProperty(mode="OFF"),
            target=scheduler.CfnSchedule.TargetProperty(
                arn=function.function_arn,
                role_arn=scheduler_role.role_arn,
                input="{}",
                retry_policy=scheduler.CfnSchedule.RetryPolicyProperty(maximum_retry_attempts=0),
            ),
        )
        CfnOutput(self, "DocumentationBucketName", value=bucket.bucket_name)
        CfnOutput(self, "DocumentationBucketArn", value=bucket.bucket_arn)
        CfnOutput(self, "ProcessorFunctionName", value=function.function_name)
        CfnOutput(self, "ScheduleArn", value=schedule_arn)
