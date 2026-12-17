"""The user's writing style (Step 5): every draft Robin writes in the user's name (emails now, WhatsApp in Step 6,
anything later) uses this, so it sounds like the user and never like an AI.

    profile.py   the style profile (greetings, sign-offs, length, formality, habits, phrases, rules, edits),
                 built locally from sent mail or pasted samples; stored only in the data folder
    examples.py  the 3-5 most similar messages the user really sent, used as style examples for each draft
    aiisms.py    THE list of AI-isms and the filter every draft goes through (+ judge(): does a sent email look
                 AI-written? such emails count less)
    feedback.py  learn from the user's edits to drafts
"""
