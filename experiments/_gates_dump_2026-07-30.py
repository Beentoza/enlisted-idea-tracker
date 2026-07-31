"""Сырьё гейтов Г1-Г3 и офлайн-замер --min-chars. Только SELECT, ни одного запроса к модели."""
import json, csv, subprocess, datetime
from pathlib import Path
from experiments import prompt_ab_full as P

OUT = Path("experiments/runs_2026-07-30/gates_2026-07-30.json")

def q(sql):
    r = subprocess.run(["sudo", "-u", "postgres", "psql", "-d", "forum_statistic",
                        "-A", "-F", "|", "-t", "-c", sql],
                       capture_output=True, text=True, check=True)
    return [l.split("|") for l in r.stdout.strip().splitlines() if l]

gold_ids = [row["post_id"] for row in csv.DictReader(
    open("experiments/goldset_manual.tsv", encoding="utf-8-sig"), delimiter="\t")]
ids = ",".join(gold_ids)

data = {
    "снято": datetime.datetime.now().isoformat(timespec="seconds"),
    "хост": subprocess.run(["hostname"], capture_output=True, text=True).stdout.strip(),
    "коммит": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
    "корпус": dict(q("""select 'post_tag', count(*)::text from post_tag
        union all select 'author_month', count(*)::text from author_month
        union all select 'ячеек_занято', count(*)::text from author_month where model is not null
        union all select 'символов', sum(length(text_clean))::text from post_tag""")),
    "полосы": dict(q("""select 'flash_ячеек', count(*)::text from author_month where tokens_output>6000 or tokens_input>13000
        union all select 'flash_постов', sum(post_count)::text from author_month where tokens_output>6000 or tokens_input>13000
        union all select 'flash_запросов_W300', sum(ceil(post_count/300.0))::text from author_month where tokens_output>6000 or tokens_input>13000
        union all select 'ячеек_больше_300', count(*)::text from author_month where (tokens_output>6000 or tokens_input>13000) and post_count>300
        union all select 'окон_у_них', sum(ceil(post_count/300.0))::text from author_month where (tokens_output>6000 or tokens_input>13000) and post_count>300
        union all select 'постов_у_них', sum(post_count)::text from author_month where (tokens_output>6000 or tokens_input>13000) and post_count>300
        union all select 'гемма_ячеек', count(*)::text from author_month where not (tokens_output>6000 or tokens_input>13000)""")),
    "коротыши_по_корпусу": {n: dict(zip(("постов", "проц_постов", "проц_символов"), r)) for n, *r in q(
        """with t as (select length(trim(text_clean)) l from post_tag)
           select n::text, count(*) filter (where l<n)::text,
                  round(100.0*count(*) filter (where l<n)/count(*),1)::text,
                  round(100.0*coalesce(sum(l) filter (where l<n),0)/sum(l),2)::text
           from t,(values (10),(15),(20),(25),(30)) v(n) group by n order by n""")},
    "голдсет": dict(q(f"""select 'постов_в_голдсете', '{len(gold_ids)}'
        union all select 'из_них_в_post_tag', count(*)::text from post_tag where forum_post_id in ({ids})
        union all select 'подпись_картинки', count(*)::text from post_tag where forum_post_id in ({ids})
              and text_clean ~* '[0-9]+ *[x×хX] *[0-9]+ *[0-9.,]* *(KB|MB|КБ|МБ)'
        union all select 'короче_15', count(*)::text from post_tag where forum_post_id in ({ids}) and length(trim(text_clean))<15
        union all select 'короче_20', count(*)::text from post_tag where forum_post_id in ({ids}) and length(trim(text_clean))<20
        union all select 'короче_25', count(*)::text from post_tag where forum_post_id in ({ids}) and length(trim(text_clean))<25""")),
    "дыра_не_скриншот": dict(q("""
        with s as (select trim(regexp_replace(regexp_replace(text_clean,
              '[0-9]+ *[x×хX] *[0-9]+ *[0-9.,]* *(KB|MB|КБ|МБ)',' ','gi'),
              '[\w.~-]+\.(png|jpe?g|gif|webp)|upload://\S+|!\[[^]]*\]|(Uploading|Загрузка|Обработка|Processing):?',' ','gi')) rest
             from post_tag where text_clean ~* '[0-9]+ *[x×хX] *[0-9]+ *[0-9.,]* *(KB|MB|КБ|МБ)')
        select 'подписей_всего', count(*)::text from s
        union all select 'остаток_меньше_2', count(*)::text from s where length(rest)<2
        union all select 'остаток_меньше_15', count(*)::text from s where length(rest)<15
        union all select 'остаток_меньше_20', count(*)::text from s where length(rest)<20
        union all select 'остаток_меньше_22', count(*)::text from s where length(rest)<22
        union all select 'остаток_меньше_25', count(*)::text from s where length(rest)<25""")),
}

g, _ = P.load_gold()
b = P.load_big()
stands = {}
for name, cells in (("gold", g), ("big", b)):
    rows = {}
    for n in (0, 10, 15, 20, 25, 30):
        f = P.apply_min_chars(cells, n) if n else cells
        rows[n] = {
            "ячеек": len(f),
            "постов": sum(len(c["posts"]) for c in f),
            "символов": sum(len((p["text"] or "").strip()) for c in f for p in c["posts"]),
            "по_ячейкам": {c["key"]: len(c["posts"]) for c in f},
        }
    stands[name] = rows
data["min_chars_офлайн"] = stands

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
print("записано:", OUT)
