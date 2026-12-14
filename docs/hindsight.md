# Find past work with Hindsight

[English](hindsight.md) | [한국어](hindsight.ko.md)

This is a manual setup example. The harness has no Hindsight connector or automatic sync. Try a fictional record first to test both retrieval and source verification.

## Start with a fictional incident

1. Follow the [Hindsight setup instructions](https://hindsight.ai/oss/developer/api/quickstart) and create a dedicated test bank. Connect your agent to that bank using the [MCP instructions](https://hindsight.ai/oss/developer/mcp-server).
2. In a sample project's incident report, write “The deployment queue stalled. The worker's disk was full. Check free space before restarting.”
3. Use Hindsight's `retain` to store the summary with the project name, relative document path and verification date. Use `recall` on the same bank to test retrieval.
4. In a new session, ask “What did we check first when deployments wouldn't start?” Check that the agent finds the disk space check and its source, then opens the original under current read permissions to verify the procedure.

Try this prompt in your agent.

```text
Search the test bank for a deployment delay.
Check the source, then give me the first check and the document path. Do not restart anything.
```

## Use real project records

- If a result is stale or conflicts with the source, follow the current document and refresh the index. If the agent cannot read the source, it should say what remains unverified.
- Select only summaries you can share with the bank and its connected models. Exclude secrets and protected documents. Keep projects with different access permissions separate.
- A retrieved approval from a past task grants no permission to act. Follow the current task's approval scope.

<!-- translated-from: hindsight.ko.md sha256:0b9ccd529dbb6d82 -->
