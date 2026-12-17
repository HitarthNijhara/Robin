# training/

`hinglish_lora.ipynb`: a Google Colab notebook (prepared, not run) that LoRA-fine-tunes a small model on **public**
Hinglish data only ([LingoIITGN/COMI-LINGUA](https://huggingface.co/datasets/LingoIITGN/COMI-LINGUA), CC-BY-4.0,
its Translation task), exports a GGUF and shows how to load it into Ollama on the Mac.

Rules: public, allow-listed datasets only; never personal data (no chats, no `feedback/labels.jsonl`, no uploads).
The notebook's first cell checks both. Robin's default brain doesn't change; compare with
`uv run python bench/hinglish_eval.py qwen3:4b robin-hinglish` first.
