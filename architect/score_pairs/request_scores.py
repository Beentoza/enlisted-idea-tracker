import re
import time

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

import constants
from helpers.logger import internal_logger as logger

PREFIX = ('<|im_start|>system\nJudge whether the Document meets the requirements based on the Query and the Instruct '
          'provided. Note that the answer can only be "yes" or "no".<|im_end|>\n<|im_start|>user\n')
SUFFIX = '<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
TO_ROMAN = {"1": "I", "2": "II", "3": "III", "4": "IV", "5": "V"}
BR_CONTEXT = re.compile(r"(?<![а-яa-z])(бр|боев\w* рейтинг\w*|ранг\w*)(?![а-яa-z])")
BR_NUMBER = re.compile(r"(?<![\w.,])(?<![A-Za-zА-Яа-яЁё]-)([1-5])(?=[^\w.,]|$|[БбBb][РрRr])")


def doc_text(patchnote: str, proof: str) -> str:
    return f"{patchnote} ({proof})"


def roman_br(suggestion: str) -> str:
    if not BR_CONTEXT.search(suggestion.lower()):
        return suggestion
    return BR_NUMBER.sub(lambda m: TO_ROMAN[m.group(1)], suggestion)


def load_model():
    t0 = time.perf_counter()
    tok = AutoTokenizer.from_pretrained(constants.SCORE_MODEL, padding_side="left")
    quant = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                               bnb_4bit_compute_dtype=torch.bfloat16)
    model = AutoModelForCausalLM.from_pretrained(constants.SCORE_MODEL, dtype=torch.bfloat16,
                                                 quantization_config=quant, device_map={"": 0})
    yes, no = tok.convert_tokens_to_ids("yes"), tok.convert_tokens_to_ids("no")
    w = model.lm_head.weight.data[[yes, no]].clone()
    head = torch.nn.Linear(w.shape[1], 2, bias=False, device=w.device, dtype=w.dtype)
    head.weight.data = w
    model.lm_head = head
    model.eval()
    torch.cuda.empty_cache()
    logger.info(f"{constants.SCORE_MODEL} loaded in {time.perf_counter() - t0:.1f} s, "
                f"{torch.cuda.memory_allocated() / 2**30:.1f} GB")
    return model, tok


@torch.no_grad()
def score(model, tok, pairs: list[tuple[str, str]]) -> list[float]:
    texts = [f"{PREFIX}<Instruct>: {constants.SCORE_INSTRUCT}\n<Query>: {roman_br(q)}\n<Document>: {d}{SUFFIX}"
             for q, d in pairs]
    lengths = [len(ids) for ids in tok(texts, truncation=True, max_length=constants.SCORE_MAX_LEN)["input_ids"]]
    buckets = {}
    for i, n in enumerate(lengths):
        width = min(-(-n // constants.SCORE_LEN_STEP) * constants.SCORE_LEN_STEP, constants.SCORE_MAX_LEN)
        buckets.setdefault(width, []).append(i)
    out = [0.0] * len(pairs)
    for width, idx in sorted(buckets.items()):
        for start in range(0, len(idx), constants.SCORE_GPU_BATCH):
            chunk = idx[start:start + constants.SCORE_GPU_BATCH]
            batch = [texts[i] for i in chunk] + [texts[chunk[0]]] * (constants.SCORE_GPU_BATCH - len(chunk))
            enc = tok(batch, padding="max_length", truncation=True, max_length=width, return_tensors="pt")
            logits = model(**{k: v.cuda() for k, v in enc.items()}, logits_to_keep=1).logits[:, -1, :].float()
            for i, x in zip(chunk, (logits[:, 0] - logits[:, 1]).tolist()):
                out[i] = x
    return out
