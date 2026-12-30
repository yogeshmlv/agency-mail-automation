# Draft generation

Reviewed 2026-12-27.

| Option | Pricing and capability | Trade-off |
|---|---|---|
| Ollama + Qwen2.5 1.5B | Local inference, Apache-licensed model variant, about 1 GB model download. Ollama supports schema-constrained JSON. | Benchmark latency and draft quality on the actual computer. RAM footprint also depends on context and runtime. |
| LM Studio | Local inference option. | Review current application terms and each downloaded model's license. Adds another runtime. |
| Gemini Developer API | Selected models have free quotas. Paid Flash-Lite class is a low-cost JSON-capable option, with batch pricing where supported. | Free tier content treatment varies by terms and region. Keep it to synthetic tests until commercial data use is approved. Current model availability and quotas depend on project and tier. |
| OpenAI / Anthropic | Metered model APIs with structured generation and batch offerings for supported models. | Budget, data processing terms, rate limits and retention must be confirmed for the actual organization, endpoint and feature. |
| Groq | Free developer tier with model-specific request and token limits. | Verify model availability, schema support, terms, and data controls. |
| OpenRouter | Free model routes have aggregate quota and per-minute limits. | Upstream providers vary in availability, license and data handling. |
| Hugging Face | Inference Providers offers plan-dependent credits and metered usage. | Individual model license and routing policy still apply. |
| Templates | No model dependency or per-draft charge. Deterministic and fast. | Less flexible wording, with human review still required. |

Recommend Ollama with the 1.5B model for the local experiment, Gemini for synthetic cloud experiments, and a currently supported paid Flash-Lite model as the first cloud cost benchmark. Use deterministic templates when inference fails or is unavailable. Compare 50 representative drafts for factual accuracy, readability, edits required and wall-clock latency before enabling any batch. Establish actual model, RPM, RPD, token context, retention and region eligibility in the chosen account before cloud activation. Do not include contact email or irrelevant PII in draft prompts.

Sources: [Ollama JSON](https://docs.ollama.com/capabilities/structured-outputs), [Qwen sizes and licenses](https://registry.ollama.com/library/qwen2.5), [LM Studio terms](https://lmstudio.ai/terms), [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing), [Gemini quotas](https://ai.google.dev/gemini-api/docs/rate-limits), [OpenAI pricing](https://openai.com/api/pricing/), [Anthropic pricing](https://docs.anthropic.com/en/docs/about-claude/pricing), [Groq limits](https://console.groq.com/docs/rate-limits), [OpenRouter limits](https://openrouter.ai/docs/api_reference/limits), [Hugging Face pricing](https://huggingface.co/docs/inference-providers/pricing).
