---
name: explore-codebase
description: Helps the user understand how a code base works through a short, plain-language overview with diagrams, which they question by adding markdown comments and Claude revises. Use when the user wants to learn or be introduced to a code base, its architecture, or its gotchas, or has left comments in one of these documents. Not for orienting Claude before a coding task or for a one-off question about the code.
---

# Explore a code base

## Key concepts

**The document is the shared understanding.** The user reads it, comments in it, and may edit it.

**Write for a smart person who has never seen this code.** Explain what the system does and how its parts work together in everyday words. Introduce an idea before its name, and define any project term the reader needs.

**Investigate thoroughly, write briefly.** Keep the overview to about 1,500 words, in short sections that each explain one idea. Checking and answering comments both tend to add material, so when something goes in, cut something less important or move it to a linked document.

**The code is the evidence.** READMEs, design docs, and code comments are useful for intent and vocabulary, but may be out of date. Confirm what they say in the code before repeating it.

**Diagrams carry the concepts.** Use Mermaid. Each diagram answers one question, such as "what are the main parts?" or "what happens when a request arrives?", with few enough boxes to take in at a glance and labels in plain words.

**A gotcha is something a reasonable person would get wrong.** Say what they would expect, what actually happens, and why it matters.

## Procedure

### 1. Investigate

Ask what the user already knows and what they care about, if they have not said. Read the existing docs for leads, then follow the main paths through the code from start to finish. Look for gotchas and limitations deliberately: failure handling, hidden assumptions, scale limits, unfinished work, and places where the docs and code disagree.

### 2. Write the overview

Create `codebase-guide/overview.md` in the repo, and add `codebase-guide/` to the file given by `git rev-parse --git-path info/exclude` so it stays out of commits. Cover what the system is for, its main parts, how they work together in one or two typical scenarios, and the three to five gotchas and limitations that matter most. Put the rest in a separate document in the same folder and link to it.

Finish with two brief sections. "Entry points" says where in the code to start reading for each main activity. "How would you...?" takes a few changes or problems someone is likely to face and gives the general approach and what to watch out for, in a few sentences each. Link to the code instead of listing names from it.

End each conceptual section with a short "Where to look" line linking to the code behind it. Record the commit the document was checked against.

### 3. Check it

Check every claim and diagram against the code, preferably with a fresh subagent asked to find what is wrong. Fix or remove what fails, then check the corrected passages again and wait for the result before handing over. Mark anything that matters but cannot be confirmed as unverified. Then reread as the newcomer: simplify what they would stumble on and cut what they do not need.

### 4. Hand it over

Tell the user where the document is and that they can add comments such as `<!-- why is this a queue? -->` anywhere in the text, then ask you to go through them. For a diagram, they can comment just below it, or inside it on a line of its own starting with `%%`, since an HTML comment there can break the rendering.

### 5. Answer the comments

Reread the document from disk, since the user may have edited it. For each comment, investigate the code, then rewrite the passage so that the question would not have come up, and remove the comment. Check the changes as in step 3. If an answer needs more room than the overview can give, put it in a separate document in the same folder and link to it. Leave a comment in place if you cannot answer it, and say what is missing.

In chat, list each question with a one-line answer and where the change is. Repeat for as long as the user has questions.

## Cautions

- **A question may reveal an error.** Check the original claim before explaining it further, and correct anything else that relied on it. Say plainly when the document was wrong.
- **Keep the user's own edits.** If one conflicts with the code, raise it instead of silently changing it.
