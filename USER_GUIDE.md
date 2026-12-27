# Welcome to beard-harness

Hi! This is your personal build assistant. You describe what you want in
plain words, and beard-harness takes care of the rest: it writes the code,
tests it thoroughly, and keeps everything running right here on your own
computer. Nothing is uploaded anywhere - your ideas and your code stay
on your machine.

This guide explains each part of the screen in everyday language. Read it
once, keep it nearby, and refer back to it whenever you are unsure.

## The Studio Tab - Where Ideas Become Apps

The **Architect Studio** is your design partner. Start by describing your
idea in the chat - something as simple as "an app that tracks my daily
habits" is a perfectly good beginning. The architect asks a few friendly
questions, suggests a plan, and keeps refining it with you until it feels
right.

- **Batch prompts folder:** drop written feature requests into the
  `prompts/` folder inside your project, and the Studio's "Batch prompts/"
  button lines them up in a sensible order. Tick the ones you like, then
  queue them all at once.
- **Just say go:** when you are happy with the plan, tell it to start
  building - or keep chatting while it works.

## The Monitor Tab - Your Peace-of-Mind Dashboard

The **Monitor** shows what is happening at a glance:

- **Graphics Card KPI:** the live temperature of your GPU. If it runs hot
  during a long build, a **Thermal Protection** badge appears and the
  harness gently pauses the model so your machine stays cool and safe.
- **Finished Builds:** completed builds land here. **Undo Last Merge**
  takes a merge back if you change your mind.
- **Restore Pre-Run Checkpoint:** every overnight run first saves a
  safety snapshot (a git backup tag). If a run goes sideways, one click
  restores your project to exactly the state it was in before the run
  started - and your current work is saved in a separate safety tag
  first, so nothing is ever truly lost.
- **Morning Report:** a plain-English summary of what happened while you
  slept - what was built, what got stuck, and what to try next.

## The Queue - Building While You Sleep

Add projects to the **Queue** and press Run. The harness works through
them one by one, overnight, without you having to watch. Each project
gets its own safety checkpoint before work begins, and each task is built
test-first: failing tests are committed first, then the working code.

If a single task runs too long or uses too many tokens, it is marked as
**blocked** and the harness simply moves on to the next task - one
runaway job can never stall your whole night.

## Your Tasks and Projects

**Your Tasks** lists everything planned for each project. Every finished
task adds a line to the project's **CHANGELOG.md** (a running history
written for humans), and the project's **USER_GUIDE.md** keeps growing so
the people who use the finished app always have clear, friendly
instructions.

## Getting Help

- Stuck on a concept? Ask the Architect Studio - when you ask a question,
  it consults this guide and answers in plain language.
- Worried about safety? Everything stays local, every overnight run is
  checkpointed, and the Undo / Restore buttons mean you can always step
  back.

That is it - describe, review, relax. Your machine does the rest.