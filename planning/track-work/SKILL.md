---
name: track-work
description: Shows planned and running work on a live status page. You can see what we agreed to, what's in progress, how long it should take, what depends on what, and where input is needed. Use when the user wants a status or plan for work with several steps, or when working on a step that's already on a page. Not for a one-off status question or a quick task.
---

# Track work

## Key concepts

**Being able to get a quick read is the whole point.** Agents have a tendency to make a status verbose and long. Aim for 3 to 8 steps with short names, under 35 characters. Everything else goes in `note`, which only shows if the user expands the step.

**The page just displays data.** The page is an artifact with a database, and the plans and steps live in the database. To update the status, write to the database with your artifact tools. The page updates itself, so there's no need to edit or republish it.

**Whoever does the work updates the status.** Each step is its own document, so several agents can update the page at once. One agent should own the plan. It adds the steps, and updates them for anything that can't, like a script.

**Don't make it look better than it is.** A step is only agreed if the user said so. Times are ranges, and a guess should be called a guess. Only show a count if we're actually counting something. Otherwise the page shows the progress we'd expect by now.

## Procedure

### 1. Find or create the page

Look for an artifact called "Work status" and add the plan to it. If there isn't one, create it from [assets/page.html](assets/page.html) as is. Once it's up, declare its database:

`{"db": {"rules": [{"path": "plans", "read": "view", "write": "owner"}, {"path": "steps", "read": "view", "write": "owner"}]}}`

If you don't have that file, get it from `https://raw.githubusercontent.com/comadan/skills/main/planning/track-work/assets/page.html`.

### 2. Add the plan

A plan goes in `plans/<plan>`, with a `title`, `order` and `updatedAt`. Set `archived` to true to hide it once it's finished.

Each step goes in `steps/<plan>-<step>`:

| Field | What it is |
|---|---|
| `plan`, `order`, `name` | The plan's id, the position, and a short name |
| `state` | `planned`, `running`, `blocked` or `done` |
| `needs` | Full ids of the steps that have to finish first. They need a lower `order`. |
| `agreed`, `agreedAt` | Did the user agree to this step, and when? |
| `low`, `high`, `basis` | Total hours as a range, and where it comes from: `guess`, or words that finish the sentence "The time is ..." |
| `startedAt` | When it started. Always set this when a step is `running`. |
| `done`, `total`, `unit`, `countedAt` | Progress we can count, and when we counted it |
| `ask`, `askUrl` | One question for the user, and an https link to where they can answer it |
| `waiting` | If it's `blocked` on something other than the user, what is it waiting for? |
| `parts` | Optional smaller steps, each with a `name` and `state` |
| `note`, `updatedAt` | Extra detail, and when this step last changed |

Every step needs the first four rows, plus `low` and `high` until it's done. The rest are only for when they apply. Times are in UTC, e.g. `2026-01-31T09:00:00Z`.

### 3. Keep it up to date

Update a step when it starts, finishes, gets stuck or needs input. If the progress no longer fits the estimate, change the estimate too. Read the step first, then merge in only the fields that changed, using the version you read.

If you hand a step to a subagent, give it the page's link, the step's id and this skill.

Scripts can't write to the page. Have the script save its count to a file, then check the file every so often and copy the count over.

### 4. Ask for input

If a step needs the user, set `ask` right away, even if other work can continue. This includes a step that's up next but not agreed to yet. The page highlights the question at the top, but it doesn't notify anyone, so ask the user directly too. Remove `ask` once they answer.

## Cautions

- **A stale page is worse than no page.** If you can't keep a step up to date, say so in its `note`.
- **Anyone who can open the page can see every plan on it.** Keep that in mind before sharing it.
