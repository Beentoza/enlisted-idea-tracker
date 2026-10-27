# SUGGESTION AND PATCHNOTE MATCHING BRANCH

## gather_news

Not all news is on the forum, and it isn't tagged there, so it is taken from the website.
I collect all the text and images. I also collect only updates, because a news post doesn't mean
the thing is actually in the game (example: the attempt to change aircraft bomb loadouts)

I collect the news, and then certain criteria decide which of them are patchnotes.
Official tags can't be trusted, they are chaotic

## separate_patchnotes

The AI goes through a news post paragraph by paragraph and checks whether it contains a change. If it does, it records it.
It also records a quote if the change was taken from the text, or just a text description if it was taken from an image.
Patchnotes are taken from images too, because sometimes they contain things the text doesn't

I recommend a strong model, because cutting updates correctly matters much more than news.
1 badly parsed news post means hundreds of lost suggestions

## separate_suggestions

The AI takes the topic text and screenshots, and its task is to find all the proposals. As a result we get "suggestions"

## add_embeddings

Every patchnote and suggestion gets a vector for the matching that follows

## find_candidates

TF-IDF is used to find valuable words. This is done because embeddings
are bad at finding names

Then comes the first cross-encoder, the cheap one. It gets the top 10 patchnotes from TF-IDF
and the top 10 from the embeddings, without duplicates, so up to 20. It returns up to 6 candidates into the
`suggestion_candidate` table. If even the best one is below `CAND_MIN_CE`, the suggestion has no candidates

Selection is incremental. A new suggestion is compared with all patchnotes released after its topic,
an old one only with those released after the previous check (`last_checked_at`). After selection
the mark moves forward, so a rerun doesn't recompute everything from scratch

## score_pairs

The second cross-encoder, the more expensive one, gets up to 6 pairs per suggestion
and writes a numeric score into `ce_score`. Only pairs without a score are scored

Then pairs with `ce_score >= SCORE_JUDGE_MIN` are passed to the judge

## patchones_suggestions_match

The AI gets 1-6 pairs at a time: 1 suggestion and N patchnotes. Only pairs without a verdict are judged.
If the AI didn't answer all of them, only the remaining ones are sent next time

The AI answers how exact the suggestion is, whether the suggestion is part of the patchnote or vice versa,
and whether the direction and the numbers match. This decision then goes to the website

The AI's explanation is not shown on the website. It exists for debugging and as protection against hallucinations
