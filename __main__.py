import json
from copy import deepcopy

import pulumi
import pulumi_aws as aws


AWSX_REPOSITORY_TYPE = "awsx:ecr:Repository"
AWS_REPOSITORY_TYPE = "aws:ecr/repository:Repository"
AWS_LIFECYCLE_POLICY_TYPE = "aws:ecr/lifecyclePolicy:LifecyclePolicy"
AWSX_LOGICAL_NAME = "repo"
PLAIN_AWS_LOGICAL_NAME = "repository"
PLAIN_POLICY_LOGICAL_NAME = "lifecycle-policy"

LIFECYCLE_POLICY_DESCRIPTION = "Expire untagged images after one day"
LIFECYCLE_POLICY_DOCUMENT = {
    "rules": [
        {
            "rulePriority": 1,
            "description": LIFECYCLE_POLICY_DESCRIPTION,
            "selection": {
                "tagStatus": "untagged",
                "countType": "sinceImagePushed",
                "countUnit": "days",
                "countNumber": 1,
            },
            "action": {"type": "expire"},
        }
    ]
}
LIFECYCLE_POLICY_JSON = json.dumps(LIFECYCLE_POLICY_DOCUMENT)


def child_urn(parent_urn: str, resource_type: str, name: str) -> str:
    return f"{parent_urn.rsplit('::', 1)[0]}${resource_type}::{name}"


def migrate_awsx_repository(
    args: pulumi.StateMigrationArgs,
) -> pulumi.StateMigrationResult | None:
    """Replace an AWSX Repository subtree with two directly managed AWS resources."""
    if not args.old_state:
        return None

    old_component = args.old_state[0]
    if old_component.get("type") != AWSX_REPOSITORY_TYPE:
        # The callback runs again on later updates. Once migrated, its root is
        # already the plain AWS repository and there is nothing left to do.
        return None

    old_repositories = [
        state
        for state in args.old_state[1:]
        if state.get("type") == AWS_REPOSITORY_TYPE
        and state.get("parent") == old_component["urn"]
    ]
    old_policies = [
        state
        for state in args.old_state[1:]
        if state.get("type") == AWS_LIFECYCLE_POLICY_TYPE
        and state.get("parent") == old_component["urn"]
    ]
    if (
        len(old_repositories) != 1
        or len(old_policies) != 1
        or len(args.old_state) != 3
    ):
        found = ", ".join(
            f"{state.get('type')}::{state.get('urn', '').rsplit('::', 1)[-1]}"
            for state in args.old_state
        )
        raise ValueError(
            "expected the AWSX repository component with exactly one direct "
            "aws.ecr.Repository child and one direct aws.ecr.LifecyclePolicy "
            f"child, found: {found}"
        )

    old_repository = old_repositories[0]
    old_policy = old_policies[0]
    migrated_repository = deepcopy(old_repository)
    migrated_policy = deepcopy(old_policy)

    # Adopt the provider-managed child's complete state and ID, but move it to
    # the top-level URN registered by version 2. The old AWSX component's parent
    # is the stack resource, which is also the new repository's desired parent.
    migrated_repository["urn"] = args.urn
    migrated_repository["parent"] = old_component.get("parent")

    # Keep the lifecycle policy as a child of the new repository. This makes the
    # two returned AWS resources one valid migrated subtree while preserving the
    # existing policy's state and provider ID.
    migrated_policy_urn = child_urn(
        args.urn,
        AWS_LIFECYCLE_POLICY_TYPE,
        PLAIN_POLICY_LOGICAL_NAME,
    )
    migrated_policy["urn"] = migrated_policy_urn
    migrated_policy["parent"] = args.urn

    # The AWSX component abstraction and its repository child converge on the
    # new plain repository. The policy has a distinct one-to-one successor.
    return pulumi.StateMigrationResult(
        new_state=[migrated_repository, migrated_policy],
        successors={
            old_component["urn"]: args.urn,
            old_repository["urn"]: args.urn,
            old_policy["urn"]: migrated_policy_urn,
        },
    )


config = pulumi.Config()
version = config.get("version") or "v1"
repository_name = config.get("repositoryName") or (
    f"pulumi-awsx-state-migration-{pulumi.get_stack()}"
)
repository_tags = {
    "example": "component-state-migration",
    "managed-by": "pulumi",
}

if version == "v1":
    # Import AWSX only in the legacy path. Version 2 below uses pulumi_aws
    # directly; after all stacks migrate, an application can remove AWSX from
    # both its program and dependencies.
    import pulumi_awsx as awsx

    active_resource = awsx.ecr.Repository(
        AWSX_LOGICAL_NAME,
        name=repository_name,
        force_delete=True,
        image_scanning_configuration={"scan_on_push": True},
        image_tag_mutability="IMMUTABLE",
        lifecycle_policy={
            "rules": [
                {
                    "tag_status": awsx.ecr.LifecycleTagStatus.UNTAGGED,
                    "description": LIFECYCLE_POLICY_DESCRIPTION,
                    "maximum_age_limit": 1.0,
                }
            ]
        },
        tags=repository_tags,
    )
    repository_url = active_resource.url
elif version == "v2":
    repository = aws.ecr.Repository(
        PLAIN_AWS_LOGICAL_NAME,
        name=repository_name,
        force_delete=True,
        image_scanning_configuration={"scan_on_push": True},
        image_tag_mutability="IMMUTABLE",
        tags=repository_tags,
        opts=pulumi.ResourceOptions(
            aliases=[
                pulumi.Alias(
                    name=AWSX_LOGICAL_NAME,
                    type_=AWSX_REPOSITORY_TYPE,
                )
            ],
            state_migrations=[migrate_awsx_repository],
        ),
    )
    lifecycle_policy = aws.ecr.LifecyclePolicy(
        PLAIN_POLICY_LOGICAL_NAME,
        repository=repository.name,
        policy=LIFECYCLE_POLICY_JSON,
        opts=pulumi.ResourceOptions(parent=repository),
    )
    active_resource = repository
    repository_url = repository.repository_url
else:
    raise ValueError("version must be either 'v1' or 'v2'")

pulumi.export("programVersion", version)
pulumi.export("repositoryName", repository_name)
pulumi.export("repositoryUrl", repository_url)
pulumi.export("activeResourceUrn", active_resource.urn)
