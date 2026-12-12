# Model provider matrix

The historical local Ollama probe reported on 2026-09-19 UTC listed eight models
and returned `OK.` from `gemma3:4b-ctx32k` through the HTTP client, including
input and output token usage. No paid provider endpoint was reported contacted.
Keep this dated observation separate from qualification of a current source,
provider or model artifact.

Core maintainers review official API and price changes at least weekly with
the vendor-discovery intake. A newly observed version or provider remains
unverified until its exact API and host contract is exercised.

Observed 2026-09-19 UTC. This matrix describes the `synapse worker` HTTP path. `Local` means a real localhost HTTP exchange against a protocol fixture; it does not mean the vendor service was contacted. `Unverified` means no authorised live call established vendor compatibility. `Unsupported` means this worker does not perform the feature. The separate OpenCode participant delegates model choice to OpenCode and does not establish any provider API claim here.

| Provider | Wire family | Auth | Model list | Stream parse | Tool calls | Usage | HTTP errors and rate headers | Cancellation | Live API |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Ollama | OpenAI-compatible local | Local | Local | Local | Local parse; execution unsupported | Local | Local | Local request abort; server stop unverified | Historical local model profile above |
| OpenAI | Chat Completions | Local | Local | Local | Local parse; execution unsupported | Local | Local | Local request abort; server stop unverified | Unverified |
| DeepSeek | Chat Completions | Local | Unverified | Local family parser | Local family parser; execution unsupported | Local family parser | Local | Local request abort; server stop unverified | Unverified |
| OpenRouter | Chat Completions gateway | Local | Unverified | Local family parser | Local family parser; execution unsupported | Local family parser | Local | Local request abort; server stop unverified | Unverified |
| Qwen | OpenAI-compatible regional endpoint | Local | Unverified | Unverified model-specific delta semantics | Local family parser; execution unsupported | Local family parser | Local | Local request abort; server stop unverified | Unverified |
| Mistral | Chat Completions | Local | Unverified | Local family parser | Local family parser; execution unsupported | Local family parser | Local | Local request abort; server stop unverified | Unverified |
| Anthropic | Messages | Local | Local | Local | Local parse; execution unsupported | Local | Local | Local request abort; server stop unverified | Unverified |
| Google | GenerateContent | Local | Local | Local | Local parse; execution unsupported | Local | Local | Local request abort; server stop unverified | Unverified |
| xAI | Chat Completions | Local | Unverified | Local family parser | Local family parser; execution unsupported | Local family parser | Local | Local request abort; server stop unverified | Unverified |
| Moonshot | Chat Completions | Local | Unverified | Local family parser | Local family parser; execution unsupported | Local family parser | Local | Local request abort; server stop unverified | Unverified |

## Response handling

`ProviderHTTPClient` returns tool calls as data. When present in a non-stream
response, tool calls must form a list of objects. Malformed collections produce
`invalid_shape` without exposing provider content. The client never runs tools,
executes model output or retries a turn. The synchronous worker requests one
JSON response. The client can also buffer server-sent events (SSE).

Both formats and model discovery share an 8 MiB response limit. The client
checks any declared length before reading and counts the bytes it receives.
It accepts a body delimited by connection close when no length or transfer
coding is present. In that case the connection itself supplies the boundary,
so a premature close can be indistinguishable from a complete response.

| Error | When it occurs |
| --- | --- |
| `response_too_large` | The declared or received body exceeds 8 MiB. |
| `invalid_content_length` | The length is malformed, repeated or combined with a transfer coding. |
| `invalid_transfer_encoding` | The transport sees a repeated or unsupported transfer coding. Only a single chunked coding is supported. |
| `incomplete_response` | The body ends before the declared length or the chunked transfer ends prematurely. |
| `connection_error` | The connection fails or a socket operation times out. |
| `cancelled` | The caller signals cancellation before dispatch or while waiting for a reply. |

A cancelled request discards the reply. Reads check for cancellation between
blocks. A blocked socket operation can delay that check until it returns or
times out. The default socket timeout is 30 seconds. It applies to individual
operations, so a multi-block response can take longer. Local cancellation
does not establish whether the provider stopped processing the request.

`ProviderReply` includes rate headers. The worker does not yet adapt its
scheduling to them. A quoted API price never implies a current account quota.

The relevant documented surfaces are [OpenAI Chat Completions](https://platform.openai.com/docs/api-reference/chat/create), [DeepSeek chat completion](https://api-docs.deepseek.com/api/create-chat-completion/), [OpenRouter chat](https://openrouter.ai/docs/quickstart), [Qwen compatible API](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions), [Mistral chat completion](https://docs.mistral.ai/api/endpoint/chat), [Anthropic Messages](https://platform.claude.com/docs/en/api/overview), [Gemini API](https://ai.google.dev/api), [xAI chat completion](https://docs.x.ai/developers/rest-api-reference/inference/chat-completions), and [Moonshot API](https://platform.moonshot.ai/docs/guide/prompt-best-practice). Vendor endpoint and model availability can change; review the exact vendor documentation and conduct an authorised live test before marking a vendor/version supported.
