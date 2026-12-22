# Handoffs and automatic builds

Each Saras story is planned in conversation, written up as a handoff in this folder, and built automatically by Claude Code in GitHub Actions.

## Owner, not Loknath

The handoffs say "Loknath" because he is the first user. **Nothing about him is hard-coded.** Wherever a handoff says Loknath, the code uses the owner from config: name, display names in meetings, email, time zone, repos. Anyone who clones the repo and runs `saras init` becomes the owner of their own Saras.

## The flow

1. **Plan.** A story is discussed and its handoff is added here as `story-NN-<name>.md`.
2. **Issue.** An issue is opened for the story, labelled `handoff`. Its body names the handoff:
   `Handoff: handoffs/story-01-joining-layer.md`. Nothing builds yet.
3. **Build.** Adding the `build` label to the issue starts `.github/workflows/build-story.yml`. Claude Code reads the handoff, builds the story on `story/<issue-number>`, runs the tests and opens a pull request that closes the issue.
4. **Auto-merge.** When the build has opened the pull request, the workflow runs the tests on that branch. If they pass, it merges the pull request and starts the next story's build, so the stories build one by one with no one waiting. If the tests fail or no pull request was opened, it comments and the chain stops.
5. **Manual merges** also start the next story (`.github/workflows/chain-next-story.yml`), for a pull request that was fixed and merged by hand.

Build stories in order: each builds on the ones merged before it. To build again after a failed run, remove the `build` label and add it back.

## One-time setup

1. Install the Claude GitHub App on this repository: https://github.com/apps/claude
2. Add a repository secret (Settings > Secrets and variables > Actions):
   - `CLAUDE_CODE_OAUTH_TOKEN`: runs on your Claude subscription. Create it by running `claude setup-token` on your computer.
   - or `ANTHROPIC_API_KEY`: runs on API credit instead. If you use this one, change the `claude_code_oauth_token` line in the workflow to `anthropic_api_key: ${{ secrets.ANTHROPIC_API_KEY }}`.
3. Make sure Actions are enabled for the repository.
4. Create the two labels:
   - `handoff`: story with a handoff, planned but not yet built
   - `build`: start an automatic build of this story

Docs: https://code.claude.com/docs/en/github-actions
