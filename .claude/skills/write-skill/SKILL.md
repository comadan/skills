---
name: write-skill
description: Writes and revises agent skills (SKILL.md files) interactively with the user. Use when the user wants to create, edit, or fix an agent skill.
---

# Write a skill

## Key concepts

**Keep descriptions concise and packed with information.** The description is essential to discoverability. Keeping the description concise and packed with key information helps.

**Allow thinking agents to think.** Good skills will let the agent reasoning capability do its job. Do not over-specify. Keep instructions general and conceptual unless a specific rule is required.

**Encode General Procedures** Encode step-by-step procedures, but keep them general and high level to avoid constraining the agent's reasoning.

**Most Skills Should Include 3 Elements:** Key concepts, procedure, and cautions.

**Short is the default.** Aim for skills to minimally specify the procedure.

**Interview the user.** It's better not to make assumptions about what the user wants. Ask questions to clarify the user's intent and desired outcome.

**Create multiple versions and ask for feedback and test.** Create multiple versions of the skill and ask the user for feedback. Test the skill with the user to ensure it meets their needs.

## Procedure

### 1. Interview the user

Key questions:

* what is the skill for?
* why is it needed?
* when should the skill be invoked? when should it not be invoked?
* which agents and tools should it work with?
* how will we know the skill is working
* what has gone wrong before, or would be costly to get wrong?

Interview the user and answer the above questions. We do not need to put the answers in the skill. This is to help you and the user understand the skill and its purpose. You can return to interviewing the user later if you need more information. This is encouraged.

### 2. Write the frontmatter

Draft this before the body, and spend the most time here.

- `name`: lowercase words joined by hyphens, 64 characters at most, the same as
  the folder name. In general, start with a verb, as if giving a command.
- `description`: 2-3 sentences. Say what the skill does, when to use it, and when not to if it could be confused with something else. Put the main use first and use words the user would actually type. Choose words that are specific and spend time creating versions and iterating.
- `disable-model-invocation: true`: add this if the skill should only run when the user types its name.

### 3. Write the body

Draft the three elements:

- **Key concepts**: the ideas that guide the agent's judgment.
- **Procedure**: the general steps, in order.
- **Cautions**: special guidance, warnings, and pitfalls.

Leave out any element that would be filler. Use an example where showing is quicker than explaining. Move long material that is only sometimes needed to a separate file, and say in SKILL.md when to read it.

### 4. Look for what was missed

After the first draft, step back and ask what you and the user have not thought about: unstated assumptions, situations the draft does not handle, ways an agent could follow it and still get a bad result. Bring the ones that matter to the user as questions, not as additions to the skill. Many will not need a line.

### 5. Edit it down

Reread the draft one sentence at a time and cut any that repeats another, is unnecessary, or that the agent would follow without being told. Then check that the skill is:

- **Understandable in one read**: if it has its own terms, data, or moving parts, it starts with a short overview of how it works. Each instruction makes sense on its own or from what came before it.
- **Simple in design**: many exceptions, limits, or fields usually mean the design is too complicated. Simplify the design, not only the wording.
- **Open-ended**: describe the approach, not the solution, and let the agent work out the rest.
- **Concrete**: replace vague advice with something the agent can act on, or cut it.
- **Plainly worded**: combine sentences that can be one simple sentence.
- **Working**: follow each step as written, using the files that come with the skill, and check the result.

Do this again after each revision.

### 6. Share versions and get feedback

Write two or three versions that differ in a way that matters, such as how much they specify or how they approach the task. Share them where the user can comment on specific lines, and tell the user how they differ and which one you recommend. Treat each comment as a pattern and fix it throughout the skill, then repeat step 5. Return to the interview if it raises new questions.

### 7. Test with the user

Try the skill on two or three real requests in a fresh session or subagent, since this conversation can hide gaps in the skill. Compare with the result without the skill, and review both with the user against what they said success looks like. If the skill is conversational, offer to have an agent play the user, with facts it reveals only when asked. If the skill will be shared, revised often, or invoked automatically, offer to save the requests as a test set, including some that should not invoke it if it is automatic. After each round, revise and offer to test again, suggesting what the next test should cover, until the user is satisfied.

## Cautions

- **Do not patch failures with special cases.** Clarify the concept or step behind the failure instead.
