# ASR and OCR

Speech-to-text with Qwen3-ASR-1.7B or faster-whisper large-v3, and burned-in subtitle OCR with RapidOCR (PP-OCRv6).
**Default host: `ssh vscode`** (KSP pod: 4×H20, driver 615, cgroup 32 CPU / 256 GiB on 2026-12-08; no ComfyUI, but a vLLM on port 8104 usually holds about 87 GB on GPU0 and on GPU1), even though the skill's general default is `train-1`.
Both ASR engines were measured on `vscode` (H20, driver 615) on 2026-12-23. OCR and CPU speeds are older, from the hanhai vscode pod (2×H20, driver 575) on 2026-11-08, which went offline on 2026-11-17. `/nfs/envs/moviedb-env.sh` is present on `vscode` (checked 2026-12-08: same file on the CephFS `/nfs` and the old NFS `/nfs1`, faster-whisper 1.2.1 / ctranslate2 4.8.2 / onnxruntime-gpu 1.25.1 import).

## Pick the source of the text

| Input | Use | Why |
| --- | --- | --- |
| Text subtitle track (`ffprobe` shows subrip/ass/mov_text) | Extract the track; skip ASR and OCR | It is the authored text |
| Single-speaker talk or podcast with clean audio, even with burned-in subtitles | ASR (either engine), then LLM correction; skip OCR | On a 32 min talk Whisper matched OCR at 97.5% and missed only end-card text, in 2 min against 27 min. OCR has its own misreads, so subtitles are not ground truth |
| Burned-in Chinese subtitles on drama or music-heavy audio, foreign-language audio, or verbatim subtitle text needed | `ocr_burned_subs.py` is the dialogue; ASR only supplements | ASR cannot produce Chinese from foreign audio. On a 120 s drama clip ASR dropped whole lines OCR read; that was measured before the ASR config fix and not retested |
| No subtitles, or image-only subtitles (PGS) | ASR, engine per the next section | Nothing else carries the words |
| Checking dialogue in a generated video | Cut a window at the expected time, `asr_transcribe.py --no-vad`, then listen | VAD swallowed whispered lines (ECHO E3). ASR is corroboration, never acceptance |
| Whole film or series ingest | movieDB pipeline, see below | Handles letterbox detection, masks, audio track choice, resume |

## Pick the ASR engine

Default to **Qwen3-ASR-1.7B** for Mandarin, dialects, Cantonese and English files on a GPU. Use **faster-whisper** (`asr_transcribe.py`) when you need CPU, under 6 GB of VRAM, ready-made sentence segments with a hallucination gate, or a cross-check. For long audio that matters, run both and read the places where they disagree.

Error rate in % (WER for English, CER otherwise; same text normalisation on both sides; language set explicitly):

| Test | Size | faster-whisper large-v3 | Qwen3-ASR-1.7B |
| --- | --- | ---: | ---: |
| FLEURS Mandarin | 300 clips | 4.42 | **2.96** |
| FLEURS Cantonese | 200 clips | 9.03 | **4.09** |
| WSC-Eval Sichuan, easy / hard | 200 clips each | 34.15 / 39.29 | **14.42 / 18.77** |
| FLEURS English | 200 clips | 5.60 | **4.03** |
| Real Mandarin talk against its burned-in subtitles | first 15 min | **4.49** | 6.51 |
| Same talk, fillers removed on both sides | first 15 min | **3.43** | 3.88 |
| Synthetic long readings against the manuscript | 9 files, 92 min | 3.42 | **1.62** |

- The five public sets differ beyond sampling error (paired bootstrap, 95%).
- On the talk Whisper is level or slightly ahead. Qwen writes fillers (啊, 对吧) that subtitles omit, and the reference is OCR text with its own errors.
- One synthetic file drives most of the last row: Whisper dropped about 75 s near the end and inserted 请不吝点赞…. Without that file it is 1.87 against 1.64.
- Median offset of line starts from the subtitles: Whisper 0.28 s, Qwen with ForcedAligner 0.10 s.

## Environment and paths

| Item | Value |
| --- | --- |
| Qwen3-ASR env | `/nfs/envs/asr-qwen3/bin/python`, called directly; do not source `moviedb-env.sh` in the same shell. qwen-asr 0.0.6, transformers 4.57.6, torch 2.16.0+cu132, so the driver must support CUDA 13. It is on the CephFS `/nfs`. Build script and frozen versions: `/nfs/envs/.build/asr/` |
| Qwen3-ASR models | `/home/share/models/Qwen3-ASR-1.7B` (4.7 GB) and `/home/share/models/Qwen3-ForcedAligner-0.6B` (1.8 GB, needed for timestamps) |
| Whisper / OCR env | `source /nfs/envs/moviedb-env.sh`. Do not `pip install` into it |
| Whisper / OCR versions | faster-whisper 1.2.1, ctranslate2 4.8.2, rapidocr 3.10.0, onnxruntime-gpu 1.25.1, torch 2.10.0+cu129 |
| Whisper model | `/home/share/models/faster-whisper-large-v3` (Systran/faster-whisper-large-v3, CTranslate2; `model.bin` 3,087,284,237 bytes); override with `ASR_MODEL` |
| OCR models | `/home/share/models/rapidocr-ppocrv6/` (`PP-OCRv6_det_small.onnx`, `PP-OCRv6_rec_small.onnx`, `ch_ppocr_mobile_v2.0_cls_mobile.onnx`); override the directory with `OCR_MODELS`. The scripts pass these paths explicitly, so they no longer depend on the env's bundled `rapidocr/models` |
| Other models | The rest of the movieDB set moved to `/home/share/models/` on 2026-11-09 too: `siglip2-so400m-patch16-384`, `fg-clip2-so400m`, `clip-vit-base-patch32`, `bge-small-zh-v1.5`, `insightface`, `TransNetV2`, `Qwen3-Embedding-4B`, `Qwen3-Reranker-4B`. The parent is root-owned, so new model dirs need `sudo mkdir` + `chown jovyan:root` |
| Old paths | `/home/share/user/chenkai/movieDB/model/<name>` are now symlinks to `/home/share/models/<name>` (replaced 2026-11-09 after a `diff -rq` check, so older deployed code keeps working). The env's bundled `rapidocr/models` is untouched and no longer used by these scripts |
| Host needs | Both `/nfs` and `/home/share`. `tb` has no `/nfs` |

Calling `/nfs/envs/moviedb/bin/python` directly without the env script loses `LD_LIBRARY_PATH`, and ctranslate2 / onnxruntime-gpu then cannot find cuDNN/cuBLAS.

## Choose the device

1. Check the cards, and the ComfyUI queue if the host runs one (`vscode` has none, but its vLLM fills GPU0–1, so ASR normally goes to GPU2 or GPU3; on the hanhai pod ComfyUI held about 52 GB per card even when idle):
   ```bash
   ssh vscode 'nvidia-smi --query-gpu=index,memory.used,memory.total,utilization.gpu --format=csv,noheader; for p in 8189 8190; do curl -s -m 5 localhost:$p/queue; echo; done'
   ```
2. **ASR:** Qwen3-ASR needs a GPU (CPU not tested): about 4.7 GB one clip at a time without the aligner, 18–21 GB at batch 32. For Whisper, if the card has at least 6 GB free and no ComfyUI queue on it is busy, use `--device cuda` and pin that card with `CUDA_VISIBLE_DEVICES=<n>`. Otherwise use `--device cpu`. On a host that does run ComfyUI, an unreachable queue counts as busy.
3. **OCR: CPU, always.** On 2026-10-11 two H200 machines hit driver hangs while onnxruntime-gpu OCR shared cards with vLLM GLM (root cause unproven), so the script has no GPU option.

| Task on `vscode`, one H20 (2026-12-23) | faster-whisper, float16 | Qwen3-ASR-1.7B |
| --- | --- | --- |
| 32 min talk with timestamps | 91 s, 21× realtime | **21 s, 90× realtime** |
| 200 short clips | 29×, one at a time | **77×** at batch 32, but only 16× one at a time |
| Model load, files cached | 4–5 s | 10–11 s; the first cold load took about 50 s |

These exclude model load. Without timestamps Qwen uses 1200 s chunks instead of 180 s, so there is less to batch: the same talk took 87 s.

| Task on the hanhai vscode pod (2026-11-08) | Speed (model load included) | Notes |
| --- | --- | --- |
| ASR, GPU float16 | 19× realtime on a 32 min talk, 45× on a 10 min drama clip | Dense speech is the slow case |
| ASR, CPU int8, 16 threads | 3× realtime on the same talk, 9× on the clip | Same completeness as GPU, so CPU is a slower substitute, not a downgrade |
| OCR, CPU, 8 workers × 4 threads, 3 fps | 3.4–4.6 frames/s | About 1.1–1.5× realtime; the 32 min talk took 27 min |

## Run Qwen3-ASR

There is no wrapper script; pipe this over stdin. `qwen-asr` cannot open m4a or mp4, so convert first. `-nostdin` is required, otherwise ffmpeg eats the start of the piped Python.

```bash
ssh vscode 'ffmpeg -nostdin -v error -y -i /path/a.mp4 -ar 16000 -ac 1 /tmp/ck-a.wav && CUDA_VISIBLE_DEVICES=2 OMP_NUM_THREADS=8 /nfs/envs/asr-qwen3/bin/python - /tmp/ck-a.wav' <<'PY'
import sys, torch
from qwen_asr import Qwen3ASRModel
M, kw = "/home/share/models/", dict(dtype=torch.bfloat16, device_map="cuda:0")
m = Qwen3ASRModel.from_pretrained(M + "Qwen3-ASR-1.7B", max_new_tokens=2048, max_inference_batch_size=8,
                                  forced_aligner=M + "Qwen3-ForcedAligner-0.6B", forced_aligner_kwargs=kw, **kw)
r = m.transcribe(audio=sys.argv[1], language="Chinese", return_time_stamps=True)[0]
print(r.language, r.text)
for w in r.time_stamps: print(w.start_time, w.end_time, w.text)
PY
```

- Timestamps are per character (per word for English) and carry no punctuation; `r.text` has the punctuation. Build sentence segments yourself.
- For many short clips pass a list to `audio`, drop the aligner, and use `max_inference_batch_size=32, max_new_tokens=512`.
- **Set `language` when you know it** (`"Chinese"`, `"Cantonese"`, `"English"`). With `language=None`, Mandarin CER went from 2.96 to 3.30: 32 of 300 clips were labelled English, mostly with correct Chinese text but sometimes in traditional characters. Very short clips can come back empty or in another language.
- **Use `language=None` when the audio may be silent.** On 60 s of silence or noise a forced `"Chinese"` returned 嗯。 while `None` returned nothing. Running a VAD first also works in principle (not tested).
- **Runaway repetition:** one 1.2 s clip in 200 generated until `max_new_tokens` and stalled its whole batch (54 s at 1,024 tokens, about 450 s at 4,096). The package collapses the repeats, so the text looks normal and only the elapsed time shows it. Keep the cap low for short clips.

## Run Whisper and OCR

Under about a minute, pipe the script over stdin. Nothing needs deploying:

```bash
S=<skill dir>/scripts
ssh vscode 'source /nfs/envs/moviedb-env.sh; python - /path/a.mp4 --device cpu' < $S/asr_transcribe.py
ssh vscode 'source /nfs/envs/moviedb-env.sh; CUDA_VISIBLE_DEVICES=2 python - /path/a.mp4 --device cuda --out /tmp/a.jsonl' < $S/asr_transcribe.py
```

Anything longer goes in tmux with a `ck-` session name and a log file:

```bash
COPYFILE_DISABLE=1 tar cf - -C $S asr_transcribe.py ocr_burned_subs.py | ssh vscode 'mkdir -p /tmp/ck-asr && tar xf - -C /tmp/ck-asr'
ssh vscode "tmux new-session -d -s ck-ocr-x 'source /nfs/envs/moviedb-env.sh; python /tmp/ck-asr/ocr_burned_subs.py /path/a.mp4 --out /tmp/ck-asr/a.jsonl 2>&1 | tee /tmp/ck-asr/a.log; echo RC=\${PIPESTATUS[0]} >> /tmp/ck-asr/a.log'"
```

Treat the job as finished only when the log has an `RC=` line. A failed SSH probe is "unknown", not "done".

| Script | Output (JSONL) | Key arguments | Final stderr line and exit |
| --- | --- | --- | --- |
| `asr_transcribe.py` | `start end text lang suspect` | `--device cpu\|cuda`, `--lang zh\|en\|ko\|ja\|auto`, `--no-vad`, `--threads` | `ASR_DONE` exit 0, `ASR_SUSPECT` exit 3 |
| `ocr_burned_subs.py` | `start end text score` | `--start --dur --fps --top --workers` | `OCR_DONE` exit 0 |

## LLM correction after ASR

Not yet measured; these rules follow from the error types seen in the ASR/OCR comparison.

- Give the model the video title and description. They carry names and terms ASR cannot infer.
- Ask for typo fixes only: no polishing, no removing spoken fillers, same line count, timestamps unchanged. Check the line count and timestamps afterwards.
- Expect some errors to survive: context cannot settle a sentence about a word choice itself ("用了‘砸’这个字" transcribed as 杂).
- Internal data goes to local models only.

## Pitfalls

- **Keep ASR sequential and without `initial_prompt`.** Both failures below exit 0 and look like normal output.
  - Sequential + `initial_prompt` turned 10 minutes opening with theme music into pure hallucination (161 chars, 42 hits of 请不吝点赞…). Without the prompt: over 600 chars, 0 hits. `condition_on_previous_text=False` did not fix it (529 chars, 6 hits).
  - `BatchedInferencePipeline` lost text silently. On the 32 min talk one 25 s passage vanished (145 chars) after a long VAD segment, at batch 16 and at batch 4. Without the prompt it lost more (640 chars in gaps of 8+). Measured against OCR, sequential mode left only the end-card text uncovered on that talk, but it is not immune: see the 75 s loss under "Pick the ASR engine". `s04_asr.py` still uses the batched pipeline, so ASR-only dialogue in movieDB may have holes.
- **The hallucination gate is a heuristic.** It knows listed phrases only, and a legitimate word can trigger the per-line `suspect` hint (…双位数的点赞). On exit 3 do not use the transcript. On exit 0 still spot-check against OCR, the expected text, or by ear.
- **Whisper on silence without VAD hallucinates** (Amara.org, 点赞订阅). With VAD a silent file returns 0 lines, which is the correct result.
- **Homophones are not errors** when checking dialogue: 他/她/它 and similar pass; wrong content fails.
- **OCR reads picture text and watermarks.** Raw frames produced Latin noise (`KCON`, `MNY`), and a corner Douyin watermark on the subtitle row was pasted into every line and made different subtitles merge. The script keeps boxes near the centre that contain CJK and drops single-frame lines. A centred logo or an end card (来抖音发现更多创作者) still gets through.
- **OCR misreads and variant characters remain.** Examples: 木知道, 上莱吧, 了→7, and traditional forms 別/沒/換. Normalise those before comparing text.
- **Set thread counts explicitly.** `vscode` reports 224 cores with a 32-CPU cgroup quota (2026-12-08); library defaults oversubscribe. Keep workers × 4 and `--threads` within the quota, and check `/sys/fs/cgroup/cpu.max` on other hosts.
- **Memory limits change.** Check `/sys/fs/cgroup/memory.max` before large runs (hanhai pod 256 GiB on 2026-11-08; `vscode` 128 GiB on 2026-11-17, 256 GiB on 2026-12-08).
- **Never upgrade onnxruntime-gpu past 1.25.1 here.** 1.27+ needs CUDA 13 and silently falls back to CPU on driver 575 (KSP hosts run driver 615; untested there). `rapidocr` also pulls in CPU `onnxruntime`, which shadows the GPU module.

## Whole film or series (movieDB)

Code is in `/home/share/user/chenkai/movieDB/code` and the manual is `README.md` one level up. The full `run_unit.sh` flow also needs a local GLM service on port 8101 and was built for 8×H200 hosts, so do not start it on `vscode` by default.

- `BURNIN_OCR=1` runs `s01c_burnin_ocr.py`, which auto-detects letterbox and overlay subtitles.
- `AUDIO_LANG=chi ASR_LANG=zh` selects and transcribes a Mandarin track.

## Coverage

**Scripts** (`asr_transcribe.py`, `ocr_burned_subs.py`): tested with a 1080p Mandarin drama clip, a full 32 min 960×720 Mandarin talk with letterbox subtitles and a Douyin watermark, and generated silence: both ASR devices, the hallucination gate in both directions, and OCR on overlay and letterbox subtitles. On the talk, ASR and OCR text agreed at 97.5% after normalising punctuation. **Not tested:** Korean/Japanese, `--lang auto`, 4K sources, noisy multi-speaker audio over full length.

**Qwen3-ASR:** tested as in the table above, plus silence and noise. **Not tested:** real multi-speaker meetings, drama audio, Japanese/Korean, hotwords/context, CPU, streaming, the vLLM backend and the 0.6B model. It has no speaker labels. The synthetic readings had been screened with Whisper when they were made, which favours Whisper slightly. Benchmark scripts and outputs: `vscode:/home/jovyan/chenkai/asr-bench/`; write-up: `Docs/多模态能力说明-20261218-claude.md` section 六 in `chenkai_airepo`.

## Not deployed

None of these models are in the shared stores or in the movieDB model directory. Evaluations below come from a 2026-10 paper survey (`movies/docs/survey_20261010/C_perception.md` in `chenkai_airepo`), not local tests. Ask before downloading, and build a separate env instead of changing `/nfs/envs/moviedb`.

| Candidate | Would add |
| --- | --- |
| FireRedASR2-AED, FireRedVAD | Chinese A/B candidate; speech/singing/music VAD |
| MOSS-Transcribe-Diarize 0.9B | Transcript with anonymous speaker labels |
| SenseVoice-Small | Emotion and audio-event tags |
| WhisperLiveKit streaming API | `Codex/H20_Whisper_中文流式ASR_施工方案_Codex_Astra.md` is a plan, marked as not executed |
