"""Shared by all passes: API key limits and converting characters to tokens.

Holds what belongs to no single branch. The limits are those of a Google AI
Studio free-tier key (check the provider's current limits) and are the same for
every pass using that model, so they must not be duplicated in branch files,
or the copies will drift apart.
"""

# Model used by all cheap passes.
GEMMA_MODEL = "models/gemma-4-31b-it"

# Per-minute window of input tokens, set below the key's actual limit: input is
# estimated from character count, not measured.
GEMMA_TPM_INPUT = 15_000
GEMMA_RPD = 14_400
GEMMA_RPM = 30

# Characters per token for text.
CHARS_PER_TOKEN_RU = 3.2
CHARS_PER_TOKEN_EN = 4

AI_FAILS_BEFORE_SLEEP = 10
AI_SLEEP_AFTER_FAILS_SEC = 60 * 30
