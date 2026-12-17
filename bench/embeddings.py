"""Which embedding model should Robin's memory use? Retrieval quality + speed on 20 FAKE memories.

    uv run python bench/embeddings.py

(a) nomic-embed-text through local Ollama (274 MB download), (b) Apple's built-in NaturalLanguage sentence
embedding (no download; needs `swiftc -O bench/nl_embed.swift -o <scratchpad>/nl_embed`, path in NL_EMBED).
Everything runs on this Mac. All memories and questions are made up.
"""

import json
import math
import os
import subprocess
import sys
import time

import ollama

MEMORIES = [
    "Bio end-sem exam is on 10 January",
    "Prefers studying at night",
    "Sister Riya's birthday is on 3 March",
    "Allergic to peanuts",
    "C programming lab is every Thursday at 2 pm",
    "Wants to learn the guitar this year",
    "Favourite food is paneer tikka",
    "Decided to drop the photography club",
    "Gym on Monday, Wednesday and Friday mornings",
    "Best friend is called Arjun",
    "Laptop is a MacBook Air with 16 GB of RAM",
    "Physics assignment 3 is due on 20 December",
    "Mom's phone is the main family contact",
    "Prefers short answers in the morning",
    "Hostel room number is B-214",
    "Planning a trip to Goa in the summer break",
    "Professor Mehta teaches Linear Algebra",
    "Drinks black coffee, no sugar",
    "Chemistry quiz is on Friday",
    "Wants to get attendance above 85 percent in every course",
]

# (question, index of the memory that answers it)
QUERIES = [
    ("when is my bio exam?", 0),
    ("when do I like to study?", 1),
    ("what should I get my sister and when?", 2),
    ("can I eat this satay sauce?", 3),
    ("what's on Thursday afternoon?", 4),
    ("what instrument did I want to pick up?", 5),
    ("order me something I'd like for dinner", 6),
    ("am I still in any clubs?", 7),
    ("should I work out tomorrow morning, it's Wednesday", 8),
    ("who's my closest friend?", 9),
    ("how much memory does my computer have?", 10),
    ("what's due before christmas?", 11),
    ("who should I call at home?", 12),
    ("keep it short, it's 8 am", 13),
    ("where do I live on campus?", 14),
    ("what are my holiday plans?", 15),
    ("who teaches maths?", 16),
    ("how do I take my coffee?", 17),
    ("any tests this week?", 18),
    ("which goal did I set for attendance?", 19),
]

NL_EMBED = os.environ.get("NL_EMBED", "")


def cos(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def nomic(texts, kind):
    prefix = "search_query: " if kind == "query" else "search_document: "
    r = ollama.Client(host="http://127.0.0.1:11434").embed(model="nomic-embed-text", input=[prefix + t for t in texts],
                                                           keep_alive="5m")
    return r.embeddings


def apple(texts, kind):
    out = subprocess.run([NL_EMBED], input=json.dumps(texts), capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def evaluate(name, embed):
    embed(["warm up"], "query")  # load the model once
    t0 = time.monotonic()
    docs = embed(MEMORIES, "doc")
    t_docs = time.monotonic() - t0
    single = []
    hits1 = hits3 = 0
    margins = []
    for q, want in QUERIES:
        t0 = time.monotonic()
        qv = embed([q], "query")[0]
        single.append(time.monotonic() - t0)
        sims = [cos(qv, d) for d in docs]
        ranked = sorted(range(len(docs)), key=lambda i: -sims[i])
        hits1 += ranked[0] == want
        hits3 += want in ranked[:3]
        others = [s for i, s in enumerate(sims) if i != want]
        margins.append(sims[want] - max(others))
    n = len(QUERIES)
    return {
        "name": name, "top1": hits1 / n, "top3": hits3 / n, "margin": sum(margins) / n,
        "query_ms": 1000 * sorted(single)[n // 2], "batch20_ms": 1000 * t_docs, "dim": len(docs[0]),
    }


def main():
    rows = [evaluate("nomic-embed-text (Ollama, 274 MB)", nomic)]
    if NL_EMBED and os.path.exists(NL_EMBED):
        rows.append(evaluate("Apple NLEmbedding (built in)", apple))
    else:
        print("(Apple skipped: build bench/nl_embed.swift and set NL_EMBED)", file=sys.stderr)
    print(f"{'model':36} {'top-1':>6} {'top-3':>6} {'margin':>7} {'1 query':>9} {'20 docs':>9} {'dim':>5}")
    for r in rows:
        print(f"{r['name']:36} {r['top1']:6.0%} {r['top3']:6.0%} {r['margin']:7.3f} {r['query_ms']:7.0f}ms "
              f"{r['batch20_ms']:7.0f}ms {r['dim']:5}")
    print("\n(Apple's time includes starting a small process each call; inside a running helper it would be lower.)")


if __name__ == "__main__":
    main()
