---
name: track-work
description: Shows planned and running work on a live status page, one line per step, with what depends on what, whether the user agreed to it, progress, time left, and where their input is needed. Use when the user wants a status, plan or progress page for work with several steps, when agreeing on such work, or when working on a step that is already on a page. Not for a one-off status question or a task done in one sitting.
---

# Track work on a status page

## Key concepts

**A quick read comes first.** The user should get the status in a few seconds: 3 to 8 steps, names under 35 characters. Put anything longer in `note`, which shows only when they select the step.

**The page is a view of stored data.** The page is an artifact, and its database holds the plans and steps. To change the status, write to the database with your artifact tools. Open pages update by themselves, so never edit or republish the page to change a status.

**Whoever does a step updates it.** Each step is its own document, so agents can update different steps at the same time. One agent owns the plan: it adds steps, and it updates steps for scripts and agents that can't write.

**Be honest about what is known.** Agreement comes only from the user's own words. A time is a range, marked as a guess until something was measured. A step has a count only if something real is counted; otherwise the page shows expected progress from the clock.

## Procedure

### 1. Find or create the page

Look through the user's artifacts for one titled "Work status", and add the plan to it. If there is none, create an artifact with that title from [assets/page.html](assets/page.html), unchanged, and declare its database:

`{"db": {"rules": [{"path": "plans", "read": "view", "write": "owner"}, {"path": "steps", "read": "view", "write": "owner"}]}}`

If that file is not next to this one, download it from `https://raw.githubusercontent.com/comadan/skills/main/planning/track-work/assets/page.html`.

### 2. Write the plan

`plans/<plan>` holds `title`, `order` and `updatedAt`. Set `archived` to true to hide a finished plan.

`steps/<id>` holds the fields below. Ids are shared by all plans on the page, so start each with the plan's id. Every step needs the first four rows, and `low` and `high` until it is done. Use the others when they apply.

| Field | Meaning |
|---|---|
| `plan`, `order`, `name` | The plan's id, the position, a short name |
| `state` | `planned`, `running`, `blocked` or `done` |
| `needs` | Full ids of the steps that must finish first, each with a lower `order` |
| `agreed`, `agreedAt` | Whether the user agreed to this step, and when |
| `low`, `high`, `basis` | Total hours as a range, and where it comes from: `guess`, or words that complete "The time is ..." |
| `startedAt` | When it started. Set it with `running`. |
| `done`, `total`, `unit`, `countedAt` | Counted progress, and when it was counted |
| `ask`, `askUrl` | The question the user must answer, in one sentence, and an https link to where they can answer it |
| `waiting` | For `blocked` on something other than the user: what it waits for |
| `parts` | Smaller steps, each with a `name` and `state` |
| `note`, `updatedAt` | Detail, and the time of this change |

Times are UTC, such as `2026-01-31T09:00:00Z`.

### 3. Keep it current

Update a step when it starts, finishes, gets stuck, needs the user, or has a better estimate. Read the document first, then merge in only the fields that change, with the version you read. When progress no longer fits the estimate, change `low`, `high` and `basis` too.

When you hand a step to another agent, give it the page's link, the step's id, and this skill or the fields to write.

A script can't write to the page. Have it save its count to a file, and check that file on a schedule that suits the length of the step.

### 4. Ask for input

Set `ask` as soon as a step needs the user, even if other work goes on. That includes a step that is next but not agreed yet. The page shows it in a box at the top. Ask the user directly as well, because the page does not notify them. Remove `ask` once they answer.

## Cautions

- **A stale page is worse than none.** If you can't keep a step current, say so in its `note`.
- **The status is only as private as the page.** Everyone who can open it can read all the plans on it.
