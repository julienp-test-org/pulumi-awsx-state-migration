# Migrate an AWSX component to plain AWS

This project exercises Pulumi's experimental state-migration support against real AWS resources. Version 1 creates an `awsx.ecr.Repository` with lifecycle management enabled; AWSX implements that as a component with an ECR repository and lifecycle policy beneath it. Version 2 removes the AWSX abstraction and registers those two existing resources directly with `pulumi_aws`.

Version 1 has a three-resource component subtree:

```text
awsx:ecr:Repository "repo"
├── aws:ecr/repository:Repository "repo"
└── aws:ecr/lifecyclePolicy:LifecyclePolicy "repo"
```

Version 2 registers two plain AWS resources instead:

```text
aws:ecr/repository:Repository "repository"
└── aws:ecr/lifecyclePolicy:LifecyclePolicy "lifecycle-policy"
```

The migration adopts both AWS child states under new URNs and preserves their provider IDs. Its successor map performs a real 3-to-2 migration:

```text
AWSX component "repo" ─┐
                       ├──▶ plain AWS repository "repository"
AWS child "repo" ──────┘

AWS policy "repo" ─────────▶ plain AWS policy "lifecycle-policy"
```

There should be no create, update, delete, or replacement operation for either AWS resource. The AWSX provider bookkeeping resource may disappear after version 2; that does not represent a cloud resource deletion.

## Prerequisites

- A freshly built CLI at `~/Projects/pulumi/pulumi/bin/pulumi` from the state-migration branch stack.
- The matching local Python SDK at `~/Projects/pulumi/pulumi/sdk/python`.
- Access to the test AWS account through `esc run pulumi/providers/all`.
- `jq` for the state-inspection commands.

This example uses a file backend. That exercises engine execution and snapshot persistence without depending on the separate Pulumi Cloud journal-v2 rollout.

## Set up

```sh
cd ~/Projects/experiments/pulumi-awsx-state-migration

export PATH="$HOME/Projects/pulumi/pulumi/bin:$PATH"
export PULUMI_HOME="$PWD/.pulumi-home"
export PULUMI_CONFIG_PASSPHRASE="local-example-only"

pulumi install

mkdir -p .pulumi-state
pulumi login "file://$PWD/.pulumi-state"
pulumi stack select dev || pulumi stack init dev
```

The checked-in stack config uses `us-west-2`. To avoid a repository-name collision, override the physical name before the first update:

```sh
pulumi config set repositoryName "pulumi-awsx-state-migration-$USER-dev"
```

## Deploy version 1

```sh
pulumi config set version v1
esc run pulumi/providers/all -- pulumi up --yes
pulumi stack export --file v1-state.json
```

Inspect the AWSX component and its two children:

```sh
pulumi stack export | jq -r '
  .deployment.resources[]
  | select(.type == "awsx:ecr:Repository"
      or .type == "aws:ecr/repository:Repository"
      or .type == "aws:ecr/lifecyclePolicy:LifecyclePolicy")
  | [.type, .urn, (.id // "-"), (.parent // "-")]
  | @tsv'
```

Save both provider IDs so they can be compared after migration:

```sh
V1_REPOSITORY_ID="$(pulumi stack export | jq -r '
  .deployment.resources[]
  | select(.type == "aws:ecr/repository:Repository")
  | .id')"
V1_POLICY_ID="$(pulumi stack export | jq -r '
  .deployment.resources[]
  | select(.type == "aws:ecr/lifecyclePolicy:LifecyclePolicy")
  | .id')"
printf 'repository=%s\npolicy=%s\n' "$V1_REPOSITORY_ID" "$V1_POLICY_ID"
```

## Migrate to version 2

```sh
pulumi config set version v2
esc run pulumi/providers/all -- pulumi preview --diff
esc run pulumi/providers/all -- pulumi up --yes
pulumi stack export --file v2-state.json
```

The migration returns two states and three successor mappings:

```text
awsx:ecr:Repository::repo                         ─┐
                                                   ├─▶ aws:ecr/repository:Repository::repository
...$aws:ecr/repository:Repository::repo           ─┘

...$aws:ecr/lifecyclePolicy:LifecyclePolicy::repo ───▶ ...$aws:ecr/lifecyclePolicy:LifecyclePolicy::lifecycle-policy
```

With the current branch stack, the migration line is:

```text
repository: state migrated: repo → lifecycle-policy; repo, repo → repository
```

The three old resources happen to share the logical name `repo`; the typed diagrams above disambiguate them. The preview ends with `Resources: 3 unchanged` for the stack, repository, and policy, with no create, update, delete, or replacement. Provider bookkeeping entries may change because version 2 no longer uses AWSX, but those are not cloud resources.

Inspect the state again and verify that the repository and policy IDs are unchanged:

```sh
V2_REPOSITORY_ID="$(pulumi stack export | jq -r '
  .deployment.resources[]
  | select(.type == "aws:ecr/repository:Repository")
  | .id')"
V2_POLICY_ID="$(pulumi stack export | jq -r '
  .deployment.resources[]
  | select(.type == "aws:ecr/lifecyclePolicy:LifecyclePolicy")
  | .id')"

test "$V1_REPOSITORY_ID" = "$V2_REPOSITORY_ID"
test "$V1_POLICY_ID" = "$V2_POLICY_ID"
printf 'repository ID preserved: %s\npolicy ID preserved: %s\n' \
  "$V2_REPOSITORY_ID" "$V2_POLICY_ID"
```

A second preview should be clean. The callback sees that the root is already a plain AWS repository and returns `None`:

```sh
esc run pulumi/providers/all -- pulumi preview --diff
```

Version 2 does not import or instantiate `pulumi_awsx`. Once every stack has migrated, the application can remove the v1 branch and the `pulumi-awsx` requirement.

## Clean up

The repository is configured with `force_delete=True`, but this example does not push any images.

```sh
esc run pulumi/providers/all -- pulumi destroy --yes
```
