### retrieval

| Pack | Embedding model | Retrieval | n | Recall@k | Recall@3 | MRR |
|---|---|---|---|---|---|---|
| it-ops | ollama/bge-m3 | hybrid-k8 | 20 | 1.0 | 0.85 | 0.82 |
| it-ops | ollama/bge-m3 | keyword-k8 | 20 | 0.95 | 0.80 | 0.83 |
| it-ops | ollama/bge-m3 | vector-k8 | 20 | 0.90 | 0.85 | 0.77 |
| qhse | ollama/bge-m3 | hybrid-k8 | 20 | 0.95 | 0.90 | 0.83 |
| qhse | ollama/bge-m3 | keyword-k8 | 20 | 0.95 | 0.90 | 0.83 |
| qhse | ollama/bge-m3 | vector-k8 | 20 | 1.0 | 0.90 | 0.85 |

### qa

| Pack | Chat model | Retrieval | n | Accuracy | Answerable acc. | Refusal acc. | Fact recall | Citation validity | Cited right doc | p50 | p95 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| it-ops | gemini/gemini-3.5-flash-lite | hybrid-k8 | 26 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 0.95 | 5.9 s | 6.4 s |
| it-ops | ollama/qwen2.5:3b-instruct | hybrid-k8 | 26 | 0.88 | 1.0 | 0.50 | 1.0 | n/a | 0.0 | 4.0 s | 9.9 s |
| it-ops | ollama/qwen2.5:7b-instruct | hybrid-k8 | 26 | 0.88 | 0.95 | 0.67 | 0.96 | 0.77 | 0.85 | 9.4 s | 14.3 s |
| qhse | gemini/gemini-3.5-flash-lite | hybrid-k8 | 26 | 0.92 | 0.90 | 1.0 | 0.90 | 1.0 | 1.0 | 6.0 s | 12.0 s |
| qhse | ollama/qwen2.5:3b-instruct | hybrid-k8 | 26 | 0.65 | 0.75 | 0.33 | 0.75 | n/a | 0.0 | 3.3 s | 5.9 s |
| qhse | ollama/qwen2.5:7b-instruct | hybrid-k8 | 26 | 0.92 | 0.90 | 1.0 | 0.90 | 1.0 | 0.95 | 8.1 s | 11.5 s |

### agent

| Pack | Chat model | Retrieval | n | Success | Tool choice | Approval gate | Fact recall | Grounded | Avg steps | p50 |
|---|---|---|---|---|---|---|---|---|---|---|
| it-ops | gemini/gemini-3.5-flash-lite | hybrid-k8 | 8 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 7.9 | 18.0 s |
| it-ops | ollama/qwen2.5:3b-instruct | hybrid-k8 | 8 | 0.62 | 1.0 | 0.88 | 0.69 | 0.75 | 16.4 | 32.9 s |
| it-ops | ollama/qwen2.5:7b-instruct | hybrid-k8 | 8 | 0.75 | 1.0 | 0.88 | 0.92 | 1.0 | 8.8 | 17.9 s |
| qhse | gemini/gemini-3.5-flash-lite | hybrid-k8 | 8 | 0.88 | 1.0 | 0.88 | 1.0 | 1.0 | 9.8 | 24.4 s |
| qhse | ollama/qwen2.5:3b-instruct | hybrid-k8 | 8 | 0.25 | 0.75 | 0.88 | 0.38 | 0.50 | 12.8 | 55.2 s |
| qhse | ollama/qwen2.5:7b-instruct | hybrid-k8 | 8 | 0.62 | 1.0 | 0.88 | 0.85 | 1.0 | 14.0 | 61.7 s |

### extraction

| Pack | Chat model | Retrieval | n | Field accuracy | Exact docs | Failures | p50 |
|---|---|---|---|---|---|---|---|
| it-ops | gemini/gemini-3.5-flash-lite | hybrid-k8 | 6 | 1.0 | 1.0 | 0 | 5.9 s |
| it-ops | ollama/qwen2.5:3b-instruct | hybrid-k8 | 6 | 1.0 | 1.0 | 0 | 6.4 s |
| it-ops | ollama/qwen2.5:7b-instruct | hybrid-k8 | 6 | 1.0 | 1.0 | 0 | 10.1 s |
| qhse | gemini/gemini-3.5-flash-lite | hybrid-k8 | 6 | 1.0 | 1.0 | 0 | 5.9 s |
| qhse | ollama/qwen2.5:3b-instruct | hybrid-k8 | 6 | 0.97 | 0.83 | 0 | 2.6 s |
| qhse | ollama/qwen2.5:7b-instruct | hybrid-k8 | 6 | 1.0 | 1.0 | 0 | 4.9 s |

Source files: `20261211T165151-it-ops-ollama_qwen2.5_7b-instruct-vector-k8.json`, `20261211T165153-it-ops-ollama_qwen2.5_7b-instruct-keyword-k8.json`, `20261211T165158-qhse-ollama_qwen2.5_7b-instruct-vector-k8.json`, `20261211T165159-qhse-ollama_qwen2.5_7b-instruct-keyword-k8.json`, `20261211T170229-it-ops-ollama_qwen2.5_7b-instruct-hybrid-k8.json`, `20261211T191505-qhse-ollama_qwen2.5_7b-instruct-hybrid-k8.json`, `20261212T082543-it-ops-ollama_qwen2.5_3b-instruct-hybrid-k8.json`, `20261212T084853-qhse-ollama_qwen2.5_3b-instruct-hybrid-k8.json`, `20261212T085824-it-ops-gemini_gemini-3.5-flash-lite-hybrid-k8.json`, `20261212T090836-qhse-gemini_gemini-3.5-flash-lite-hybrid-k8.json`, `20261212T091206-it-ops-gemini_gemini-3.5-flash-lite-hybrid-k8.json`, `20261212T091633-qhse-gemini_gemini-3.5-flash-lite-hybrid-k8.json`, `20261212T110518-it-ops-ollama_qwen2.5_7b-instruct-hybrid-k8.json`, `20261212T111518-qhse-ollama_qwen2.5_7b-instruct-hybrid-k8.json`, `20261212T112459-it-ops-ollama_qwen2.5_3b-instruct-hybrid-k8.json`, `20261212T113516-qhse-ollama_qwen2.5_3b-instruct-hybrid-k8.json`
