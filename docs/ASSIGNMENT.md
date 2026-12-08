# Assignment

Design an agent of your own, write a short design doc for it, build it, deploy it to Google Cloud Run, and present it during the final class.
What you're building
Pick a user and a problem. Design and build an agent that solves it. There are no limits on what the agent is or does, only that it employs concepts from the class.
Your project must:

Come with a design doc (see below).
Use at least three concepts from class, from at least two groups in the concept menu.
Be new work, or build on your Project 1 or 2. If you build on an earlier project, you have to go well past it. Only what you add for this project is graded.
Be deployed to GCP Cloud Run.
Be presented, live in class on 12/10 or as a recorded video.

You may notice that the exact requirements are vague. This is by design. The most important part of this assignment is that you're creative with it and that you take risks.

Design doc
Write DESIGN.md and commit it to the root of your repo. Start it before you build and update it as your design changes.

Sections
The design doc should have six sections:

User story: A user storyLinks to an external site. describing who your target user is and why they’re using the application. For example, a statement: "As a [type of user], I want [a goal] so that [a benefit]."
Design: How the agent works. How does it connect (READ/WRITE) to its data and environment? If there are multiple agents, how do they interact? A diagram is welcome.
Evaluation: How you show the agent delivers on the user story. Describe how you would source example tests and judge the behavior of the agent (creating the actual eval dataset and evals is optional).
Token cost: Include an estimate of how much the agent costs to run per-task.
Metrics: If you were to scale this up to many users, what would you track?
Risks: What you were least sure would work, and how it turned out.

Concept menu
Pick at least three concepts to include in your design, from at least two groups.
Larger groups come with larger expectations. Here, that means one extra concept per team member (2 team members => 4 concepts, 3 team members => 5 concepts).
Tools and Harnesses

Structured output
Guardrails
Human-in-the-loop approval
RunContext / State
Hooks
Dynamic instructions
Deferred tool loading

Reasoning

Inspecting reasoning tokens
Dynamic reasoning effort

Evaluation

An offline eval suite (a gold or silver dataset with deterministic checks)
Model-as-a-judge w/ golden example and/or rubric
pass@1, pass@k, pass^k
Online evals
A write-up on your hill-climbing loop

Observability

Tracing w/ OpenTelemetry or another standard hooked into an observability tool like Langfuse

RAG

Semantic RAG
Reranking
Hybrid search
Filesystem RAG

Text2SQL

Text2SQL
Named entity matching
Permissions on your data access
Generating charts

Multi-Agent

Agent-as-tool-call
Handoff
Parallel fan-out
Generator/Critic pattern
Router pattern
Inbox + background agents
Deep research

Memory and Context

Memory across sessions
Context trimming or truncation
Context summarization
KV-Cache-aware context management

Coding Agents

Code execution
Running code in a sandbox
Including a third-party MCP Server
Using your own MCP Server
Code-mode tool calling
Dynamically loading skills

README
Your README.md should:

Describe the project and link to the deployed agent.
List three tasks for the grader to try. For each, give the exact steps and what the grader should see.
List each concept you used and the file where it lives.

How it's graded
Section

Points

What we assess

Basics

2

A README and a valid submission.json.

Design doc

8

That it meets all the above criteria.

Functionality

8

That it’s deployed, usable, and accomplishes your user story.

Concepts

8

Each concept you named is employed.

Creativity and risk

8

The agent does something interesting. You took a real risk and reported what happened.

Presentation

6

A working demo, live or on video. Good use of your time.

How to submit
Submit your GitHub repo URL on Courseworks by Wednesday 12/9 at 11:59pm. One person submits per group.

Repo
At the root of your repo:
README.md
DESIGN.md
submission.json, listing every team member's Columbia UNI or email in authors, including your own:
{
  "deploy_url": "https://your-agent.example.run.app",
  "authors": ["abc1234", "xyz9876"]
}
Private repos are fine. Just add these GitHub accounts as collaborators (Settings > Collaborators > Add people): codeboi07, bhuvighosh3, nniishhh, x.
Deployment
Deploy to Cloud Run with continuous deployment from GitHub, following Deploying to Cloud Run from GitHubLinks to an external site..
Graders wait up to 5 minutes per task.
Keep it running until grades are released.

----
