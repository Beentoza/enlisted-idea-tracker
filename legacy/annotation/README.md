11/04/2026
THIS PART OF THE CODE IS NOT USED IN RUNNER FOR NOW*
AND WASN'T ADAPTED TO ENG PART OF THE FORUM*

The annotation module produces a summary of ALL users, part by part.
It works on the first run and on repeated runs
The output is a summary, a short digest of all the messages. Along with it come themes (their number depends on the number of input posts), and every message gets the id of the theme it is linked to. No link means theme 0.
Every message also gets a tone (neutral, friendly, deescalate, challenge, condescend, dismiss, mock_dev)


pre_run.py runs first:
- picks the authors to annotate (wrapped_eligible): at least topics_count topics or at least posts_count posts
- spreads their posts over author_month (a cell is one author in one month)
- cuts cells into author_part, because some users go over the limit an LLM can handle (part_size posts per part, and a part has to fit the token budget). The ideal size may differ and depends on the average post length
- sets posts.part_id for each post

A repeated pre_run touches only new posts: they go into new parts, and part_no continues the numbering

2 models take part in the run (LLM_MODEL and SLM_MODEL in constants/posts.py):
- gemma-4-31b-it
- gemini-3.1-flash-lite

We use the Google AI Studio free tier
I didn't find good models for this on OpenRouter, all of them made too many errors

Check the model limits in Google AI Studio, they change

SLM and LLM work in parallel, not in 2 passes, to save time
SLM is weaker than LLM, so it gets the lighter parts first, and LLM gets the bigger ones
A part goes to Gemma only if the whole cell fits its budget, so that parts of one cell are not annotated by two different models

The prompt (PROMPT_TOKENS) is already included in the constants and counted when picking parts
Despite the LLM's big limit, it breaks on large inputs, loses most of the output and so on
So the budget is set below the model limit: LLM_TOKENS_INPUT / LLM_TOKENS_OUTPUT, SLM_TOKENS_INPUT / SLM_TOKENS_OUTPUT
(THE NUMBERS MAY CHANGE DEPENDING ON THE LANGUAGE, THE RUN WAS DONE ON RUSSIAN)

SLM is slow to generate an answer, so we run SLM_WORKERS async workers and, when possible, send requests that fit the per-minute quota together
LLM answers faster and sleeps between requests. We deliberately stay within the RPD limit

The input is all messages of one part
plus prompt.txt

The expected output is summary (what the user was doing) - string
themes - a list of dicts
id = id
name = the name, the theme itself
anchor - a quote from a message. It was added specifically against AI hallucinations, and with this field the model became more stable


id: 1, name: "Перенос БП", anchor: "Опять перенесли БП"


and all the messages that were sent to it, each with these additions:
tone - one of the tones (neutral, friendly, etc.)
theme - which theme the message is linked to. If none, 0 is set
fit - the type of link: none, related or core. core - directly related, related - indirectly related, none is set when theme = 0

summary and themes are written to author_part, tone/theme/fit to posts (tag/theme/fit)


If something went wrong and the answer didn't come back in the required form, the part gets status failed and retries +1, and it goes back to the common pool.
If fewer than LOST_POSTS_PERCENT of the posts were lost, the part counts as done. If more were lost, the tags of the returned posts are written, but the part is marked failed
After MAX_PART_RETRIES attempts the part is no longer taken. Sometimes a part fails permanently, for example because of indecent content in the message itself

If a part is claimed (model is set) but has no status for longer than SWEEPER_TIMER_MIN, the sweeper returns it to the pool


pre_run.py - author selection, author_month, cutting into author_part, posts.part_id
main.py - entry point, runs the LLM lane, SLM_WORKERS Gemma workers and the sweeper asynchronously
parts.py - the LLM and SLM lanes themselves and the sweeper
select_parts.py - the layer between parts.py and the database, picks parts for both models
collect_posts.py - fetches the posts of each part
request_parts.py - request and response validation
AI_request.py - response schema, serialization, model request, splitting the answer into ok/partial/bad
route_parts.py - writes the result to the database and marks failures
prompt.txt - the prompt

Run: pre_run.py first, then main.py


