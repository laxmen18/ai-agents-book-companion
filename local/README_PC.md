# Running the book's local measurements on the RTX 3060 Laptop GPU (6 GB)

Everything here runs on your PC, against Ollama. The results land in
`companion/local/results/` inside the book folder, where Claude reads them and
writes the tables.

## One-time setup (about 30 minutes, mostly downloads)

1. **Install Ollama for Windows** from ollama.com and start it (it sits in the tray).
2. **Settings, once** (PowerShell):
   ```
   setx OLLAMA_NUM_PARALLEL 8
   ```
   Then quit Ollama from the tray icon and start it again.
3. **Pull the models** (about 15 GB in total):
   ```
   ollama pull llama3.2:3b
   ollama pull llama3.2:1b
   ollama pull qwen3:1.7b
   ollama pull llama3.2:3b-instruct-fp16
   ollama pull llama3.2:3b-instruct-q8_0
   ollama pull llama3.2:3b-instruct-q4_K_M
   ollama pull llama3.2:3b-instruct-q3_K_M
   ```
   These are sized for the RTX 3060 Laptop GPU's 6 GB: every timing run fits entirely in
   video memory, so the numbers measure the GPU and not a spill into system RAM.
4. **Python 3.10 or newer.** Check with `python --version`. For the tokenizer table only:
   ```
   pip install tiktoken transformers
   ```

## Batch 1 (overnight, about 6 to 9 hours)

Before starting: plug the laptop in, set Windows power mode to Best performance, close games, browsers with video and other GPU programs, and keep the lid open so it does not overheat. A hot laptop slows down and the timings show it. Then, in PowerShell:
```
cd C:\Users\laxme\AI_Agents_Book\companion\local
python batch1.py --quick
```
The quick run takes a few minutes and only checks that everything works. If it ends
without "failed" lines, start the real run and leave the PC on:
```
python batch1.py
python ch05_tokenizers.py
```
To run one part at a time: `python batch1.py --only ch10` (parts: ch10 ch73 ch74cpu
ch74quant ch74conc ch11 ch19). The long one is ch19 (several hours).

## What it measures

| Part | Book section | What |
|---|---|---|
| ch10 | §10.1 | time to first token and decode time for three call shapes |
| ch73 | §73.3 | time to first token with and without a cached prefix, 5k to 30k tokens |
| ch74cpu | §74.4 | prefill and decode speed, GPU against CPU |
| ch74quant | §74.3 | tool-call validity and 16k retrieval at 16, 8, 4 and 3 bits |
| ch74conc | §74.5 | throughput and latency at 1, 2, 4 and 8 parallel requests |
| ch11 | §11.4.1 | the annotated trace, 20 runs |
| ch19 | §19.6, §19.8 | the harness comparisons, 10 runs per task |
| ch05_tokenizers | §5.1.2 | token counts in three tokenizers |

When it finishes, tell Claude "batch 1 is done".
