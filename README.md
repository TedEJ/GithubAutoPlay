# GithubAutoPlay
An attempt to automatically have development through Claude and version handling through Github

## About this project
This project is developed and updated only by Claude, without human interaction. Ideas and tasks are handed to Claude as GitHub issues.

## Workload levels
Every new issue must have a workload level set as a label. The level shows how many tokens are expected to be needed to solve the task:

- **Low**
- **Medium**
- **High**

## Workflow for issues
This is the short version. The full, detailed workflow, including verification gates, is in [WORKFLOW.md](WORKFLOW.md), and Claude reads it together with [CLAUDE.md](CLAUDE.md).

1. Review the issue. Check that the workload level matches the description and Claude's own estimate of token use. If the level is wrong, update the level to a higher or lower one instead of performing the issue. Then continue, or take another issue that is within token reach.
2. Fetch the main branch.
3. Check out a new branch named after the issue, for example `feature-Update-ReadME`.
4. Perform the updates.
5. Create a pull request that is set to merge automatically. Create new issues from comments in the pull request, and set Low, Medium or High as the workload level on each new issue. After the merge, close the issue with a completion record: a comment that says which subagents did the work, on which model and effort, and what they used in tokens, tool calls and time (see "Completion record" in section 10 of [WORKFLOW.md](WORKFLOW.md)). A Claude Code session in a local terminal does all of this itself with `gh` once the owner has run `gh auth login` (the credential stays in the operating system's keyring, never in the repository); workers never use `gh`.

## Safeguards for automatic merge
Pull requests are merged automatically, so changes must never go straight into `main`. The following safeguards apply (see issue #3):

- Direct pushes to `main` are blocked. All changes go through a pull request.
- Before a pull request is created, all verification gates in [WORKFLOW.md](WORKFLOW.md) must pass. Steps for testing and verification are added there.
- The required status check `checks` (GitHub Actions, defined in `.github/workflows/ci.yml`) must pass before a pull request can be merged. A pull request with a failing check cannot be merged.
- A GitHub Action (`.github/workflows/auto-merge.yml`) enables auto-merge on every new pull request from this repository. The pull request then merges by itself as soon as `checks` is green, without anyone clicking merge.
- A pull request names its issue with `Closes #N` (or `Refs #N` if it does not finish the issue). Issues are not closed by the auto-merge Action: the manager (the agent) closes the issue after the merge, after ticking every task box in the issue and posting the completion record (section 5 of [WORKFLOW.md](WORKFLOW.md)).
- To keep a pull request from merging automatically, add the label `no-auto-merge` when the pull request is opened, or open it as a draft. Pull requests from forks never get auto-merge.

The check currently verifies that the required files exist and that relative links in the Markdown files work. More steps, such as tests, are added to the same job when the project has code, so the required check name stays `checks`. If the check fails, fix the problem on the same branch and push again.

Changing branch protection and repository settings requires owner rights and is done by the repository owner. The settings, workflows and token requirements are collected in [GitRequirements/README.md](GitRequirements/README.md).

Helper scripts for checks, GUI verification and pull request descriptions live in `scripts/`, and [WORKFLOW.md](WORKFLOW.md) explains when to use each one. Issue templates for ordinary tasks and for GUI tasks are in `.github/ISSUE_TEMPLATE/`. Every issue needs a line `Depends on: #N, #M` (or `Depends on: None`) in its Notes section, and an issue is only taken when all issues it depends on are closed (see section 2 of [WORKFLOW.md](WORKFLOW.md)).

Work can be split between a manager and worker agents (a Designer/Developer and a Reviewer); the roles and the flow are in section 10 of [WORKFLOW.md](WORKFLOW.md). The roles are defined as Claude Code agents in `.claude/agents/`, and hooks in `.claude/hooks/` keep the Reviewer read-only and stop the Designer/Developer from pushing or using the network. The work can be run in two ways (directly in the app, or with the agents in a local terminal); "Two ways of working" in section 10 of [WORKFLOW.md](WORKFLOW.md) says when to choose which. The project skill `subagent-delegation` in `.claude/skills/` chooses the model and effort for each worker.

What we learned from working this way is written down in [RETROSPECTIVE.md](RETROSPECTIVE.md).

Small projects built from issues live in [applications/](applications/README.md).
