# Skills

Concise skills for [Claude Code](https://claude.com/claude-code). Each one is a folder with a `SKILL.md` file that tells Claude how to do a particular kind of task.

| Skill | What it does |
|---|---|
| [explore-codebase](coding/explore-codebase/SKILL.md) | Explains how a code base works in a short, plain-language document with diagrams. You ask questions by adding comments to the document, and Claude revises it to answer them. |
| [regularized-prompt-tuning](prompting/regularized-prompt-tuning/SKILL.md) | Tunes a prompt on labeled examples, with penalties that stop it from getting long or overfitting. [How it works](prompting/regularized-prompt-tuning/README.md), with diagrams. |
| [track-work](planning/track-work/SKILL.md) | Shows planned and running work on a live page you can read in seconds: progress, time left, what depends on what, and where your input is needed. |
| [write-prompt](prompting/write-prompt/SKILL.md) | Principles and gotchas for writing, tuning, and debugging prompts, classifiers, and other instructions for an LLM. |
| [write-skill](.claude/skills/write-skill/SKILL.md) | Guides you through creating a skill, from interview to testing. |

## Skills Manifesto

I believe the best context is short context. If you can get away with saying it in fewer words, you probably should. Being concise will inadvertently bleed into making the agents output more concise. This library of skills is a set of just long enough skills to get the jobs done.

## Install

Clone this repo, then link the skills you want into your personal skills folder. Run this from the root of the repo:

```sh
mkdir -p ~/.claude/skills
ln -s "$PWD/coding/explore-codebase" ~/.claude/skills/
```

The skill is then available in all your projects, and pulling this repo updates it.

`write-skill` needs no install when you are working in this repo. To use it elsewhere, link `.claude/skills/write-skill` the same way.

## Use

Ask for what you want ("help me understand this code base"), or type the skill's name, such as `/explore-codebase`.

## Add a skill

Open this repo in Claude Code and run `/write-skill`. Put the new skill in the folder for its topic, such as `coding`. Only skills for working on this repo belong in `.claude/skills`.

## License

[MIT](LICENSE)
