---
name: track-agent-work
description: Keeps a live page of a plan's steps, showing what the user agreed to, progress, time left, and questions for the user. The coordinating agent updates the page as subagents report back. Use whenever work has multiple steps that might take a while to finish, or when the user asks for the plan or status of that work. Not for a quick task.
---

# Track agent work

## How it works

The user follows the work on a web page called "Plan and progress". It shows the plan's steps, what's done, what's running, how much time is left, and any question for the user, as a list, a timeline or a flow chart. The goal is for the user to understand the status in a few seconds.

The page comes with this skill, ready to use. The plan is saved as JSON, separately from the page. The page loads the plan, draws it, and shows any change by itself. To update the status, change the plan's JSON and save it. You don't need to read or change the page's code. Keep one page per project, with all of the project's plans on it.

The plan is saved in one of two places:

- **Claude artifact:** in the artifact's database, on claude.ai's servers. The coordinator changes it with the artifact tools.
- **Anywhere else:** in a file called `plans.json`, next to the page. The coordinator edits the file.

The coordinator of the work makes every update, so two agents can't overwrite each other. Subagents tell the coordinator when they start, finish or get stuck, and how far along they are. An agent working alone is its own coordinator.

```mermaid
flowchart LR
  S[Subagents] -->|report progress| C[Coordinator]
  C -->|saves and updates the plan| P[Page]
  P -->|shows status and questions| U[User]
  U -->|answers| C
```

## What's in a plan

A plan has:

- **Title:** a short name for the work
- **Goal:** what we'll have when it's done
- **Hours:** the first estimate for the whole plan, which stays the same so the user can see if the work is running late
- **Updated:** when the plan was last saved
- **Steps:** the work, in order
- **Details (optional):** a paragraph or two on what the work is and why we're doing it, which the page shows when the user clicks "More"

Each step has:

- **Name:** a few words that say what gets done
- **Status:** planned, running, stuck or done
- **Agreed:** whether the user said yes to this step
- **After:** the earlier steps it needs results from
- **Hours:** the shortest and longest time the whole step should take
- **Started:** when work on it began

A step can also have:

- **Progress:** a count, like "312 of 750 rounds"
- **Question:** something the user needs to decide
- **Finished:** when the step was done
- **Details:** a paragraph or two that the page shows when the user clicks the step. Someone who opens only that step should be able to tell what it is, why we're doing it, and what we'll have when it's done.

Here's a plan with two steps:

```json
{
  "title": "Local model tuning",
  "goal": "Find out which of the three groups writes the best prompt.",
  "hours": [40, 48],
  "updated": "2026-01-31T15:00:00Z",
  "steps": [
    {
      "name": "Tune the prompts",
      "status": "running",
      "agreed": true,
      "after": [],
      "hours": [40, 50],
      "started": "2026-01-30T21:00:00Z",
      "progress": "312 of 750 rounds",
      "details": "3 groups of 5 runs. Keep the laptop plugged in."
    },
    {
      "name": "Compare the groups",
      "status": "planned",
      "agreed": false,
      "after": ["Tune the prompts"],
      "hours": [1, 2],
      "question": "Should I include the runs that stopped early?"
    }
  ]
}
```

The page works out the progress bars and the likely finish from the hours, start times and counts of the steps. Without a count, the bar shows how far along the step should be by now.

### Branches, decisions and loops

Most plans only need the fields above. Use these when the work really splits, waits on a choice, or repeats. Don't add steps or branches just to fill a view.

- **Branch:** the name of the line of work a step belongs to, like "Website", when several lines run at the same time. It gives the line a name, a color and a row in the timeline. Steps before the work splits, or after it comes back together, don't have one.
- **Options:** the choices, on a step where the user picks one. When they pick, save it as `chosen`, which also marks the step as done.
- **If:** the option a step depends on. The page removes the step if the user picks another one.
- **Repeat:** on the last step of a loop, how the loop works. The hours of its steps are for one round. When a new round starts, raise `round` and update the steps in the loop.

The plan can also have `branches`, and `repeat` can have `details`, to say what a branch or a loop is for. Here are these fields, with the rest of each step left out:

```json
{
  "branches": {"Website": "Lets people order without calling us."},
  "steps": [
    {"name": "Pick a design", "options": ["Simple", "With photos"]},
    {"name": "Take the photos", "after": ["Pick a design"], "if": "With photos"},
    {"name": "Build the page", "after": ["Pick a design", "Take the photos"], "branch": "Website"},
    {
      "name": "Test the page",
      "after": ["Build the page"],
      "branch": "Website",
      "repeat": {
        "from": "Build the page",
        "until": "5 of 5 people can order",
        "round": 1,
        "max": 3,
        "details": "Each round fixes what stopped people from ordering."
      }
    }
  ]
}
```

## Procedure

### 1. Set up the page

Use the project's "Plan and progress" page if it has one. Otherwise, set one up from [assets/page.html](assets/page.html) ([copy on GitHub](https://raw.githubusercontent.com/comadan/skills/main/planning/track-agent-work/assets/page.html)):

- **Claude artifact:** publish the page, then turn on its database with these rules, so that anyone who can open the page can read the plan and only the owner can change it: `{"db": {"rules": [{"path": "plans", "read": "view", "write": "owner"}]}}`
- **Anywhere else:** put the page, as `index.html`, and `plans.json` in one folder, and serve the folder with any web server, like `python3 -m http.server --bind 127.0.0.1`.

Add the page's link, where the plan is saved, and a reminder to keep it up to date to the project's agent instructions, such as `AGENTS.md` or `CLAUDE.md`, so later sessions keep updating it.

### 2. Add the plan

Break the work into the steps the user would ask about, and put smaller tasks in the details. Link each step to the ones it needs, because a step with no links looks separate from the rest of the work. Give the plan a short name, fill in the template in [assets/plans.json](assets/plans.json), and save it.

- **Claude artifact:** save it in the database as `plans/<short-name>`.
- **Anywhere else:** add it to `plans.json` under its short name: `{"<short-name>": <plan>}`.

### 3. Agree on the plan

Give the user the link to the page. Ask what they'd change and which steps they agree to, then update the plan with their answers.

### 4. Keep it up to date

Ask each subagent to report when it starts, finishes or gets stuck, and to include a count if it has one.

For a long-running process, get the count from its logs or output files.

Add each new chunk of work to the plan before starting it, whether the user asked for it or you found it's needed. Update the plan when a step starts, finishes or gets stuck. Don't wait until the end or until the user asks. During a long step, update it at least every few hours. Each time, read the saved plan, change the steps that moved, set `updated` to the current time in UTC, and save it. If a step will finish outside its hours, change the hours too. If you add a step, also link the later steps that need it.

### 5. Ask for feedback

When the user needs to decide something, add the question to its step and also ask in the conversation, because the page doesn't send notifications. When they answer, remove the question and update the step.

When a step is done, tell the user what came out of it and ask whether the rest of the plan still makes sense. On a Claude artifact, the user can also comment on the page, so check for comments before each update.

## Cautions

- **Mark a step as agreed only after the user says yes to it.** If you add a step later, it starts as not agreed.
- **Check every plan on the page before you share it.** Everyone with access sees all of them.
