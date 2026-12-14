### retrieval

| Pack | Embedding model | Retrieval | n | Recall@k | Recall@3 | MRR |
|---|---|---|---|---|---|---|
| it-ops | gemini/gemini-embedding-001 | hybrid-k8 | 20 | 1.0 | 0.95 | 0.93 |
| it-ops | ollama/bge-m3 | hybrid-k8 | 20 | 1.0 | 0.85 | 0.82 |
| it-ops | ollama/bge-m3 | keyword-k8 | 20 | 0.95 | 0.80 | 0.83 |
| it-ops | ollama/bge-m3 | vector-k8 | 20 | 0.90 | 0.85 | 0.77 |
| qhse | gemini/gemini-embedding-001 | hybrid-k8 | 20 | 1.0 | 0.90 | 0.92 |
| qhse | ollama/bge-m3 | hybrid-k8 | 20 | 0.95 | 0.90 | 0.83 |
| qhse | ollama/bge-m3 | keyword-k8 | 20 | 0.95 | 0.90 | 0.83 |
| qhse | ollama/bge-m3 | vector-k8 | 20 | 1.0 | 0.90 | 0.85 |

### qa

| Pack | Chat model | Retrieval | n | Accuracy | Answerable acc. | Refusal acc. | Fact recall | Citation validity | Cited right doc | p50 | p95 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| it-ops | gemini/gemini-3.5-flash-lite | hybrid-k8 | 26 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 6.1 s | 7.2 s |
| it-ops | ollama/qwen2.5:3b-instruct | hybrid-k8 | 26 | 0.88 | 1.0 | 0.50 | 1.0 | n/a | 0.0 | 4.0 s | 9.9 s |
| it-ops | ollama/qwen2.5:7b-instruct | hybrid-k8 | 26 | 0.92 | 0.95 | 0.83 | 0.96 | 0.86 | 0.90 | 9.5 s | 17.1 s |
| qhse | gemini/gemini-3.5-flash-lite | hybrid-k8 | 26 | 0.92 | 0.90 | 1.0 | 0.90 | 1.0 | 1.0 | 6.0 s | 7.1 s |
| qhse | ollama/qwen2.5:3b-instruct | hybrid-k8 | 26 | 0.65 | 0.75 | 0.33 | 0.75 | n/a | 0.0 | 3.3 s | 5.9 s |
| qhse | ollama/qwen2.5:7b-instruct | hybrid-k8 | 26 | 0.92 | 0.90 | 1.0 | 0.90 | 1.0 | 1.0 | 8.3 s | 11.2 s |

### agent

| Pack | Chat model | Retrieval | n | Success | Tool choice | Approval gate | Fact recall | Grounded | Avg steps | p50 |
|---|---|---|---|---|---|---|---|---|---|---|
| it-ops | gemini/gemini-3.5-flash-lite | hybrid-k8 | 8 | 0.88 | 1.0 | 0.88 | 1.0 | 1.0 | 7.8 | 18.1 s |
| it-ops | ollama/qwen2.5:3b-instruct | hybrid-k8 | 8 | 0.62 | 1.0 | 0.88 | 0.69 | 0.75 | 16.4 | 32.9 s |
| it-ops | ollama/qwen2.5:7b-instruct | hybrid-k8 | 8 | 0.88 | 1.0 | 0.88 | 1.0 | 1.0 | 7.8 | 18.3 s |
| qhse | gemini/gemini-3.5-flash-lite | hybrid-k8 | 8 | 0.88 | 1.0 | 0.88 | 1.0 | 1.0 | 10.0 | 23.8 s |
| qhse | ollama/qwen2.5:3b-instruct | hybrid-k8 | 8 | 0.25 | 0.75 | 0.88 | 0.38 | 0.50 | 12.8 | 55.2 s |
| qhse | ollama/qwen2.5:7b-instruct | hybrid-k8 | 8 | 0.88 | 1.0 | 1.0 | 0.92 | 1.0 | 10.9 | 83.7 s |

### extraction

| Pack | Chat model | Retrieval | n | Field accuracy | Exact docs | Failures | p50 |
|---|---|---|---|---|---|---|---|
| it-ops | gemini/gemini-3.5-flash-lite | hybrid-k8 | 6 | 1.0 | 1.0 | 0 | 5.9 s |
| it-ops | ollama/qwen2.5:3b-instruct | hybrid-k8 | 6 | 1.0 | 1.0 | 0 | 6.4 s |
| it-ops | ollama/qwen2.5:7b-instruct | hybrid-k8 | 6 | 1.0 | 1.0 | 0 | 10.1 s |
| qhse | gemini/gemini-3.5-flash-lite | hybrid-k8 | 6 | 1.0 | 1.0 | 0 | 5.9 s |
| qhse | ollama/qwen2.5:3b-instruct | hybrid-k8 | 6 | 0.97 | 0.83 | 0 | 2.6 s |
| qhse | ollama/qwen2.5:7b-instruct | hybrid-k8 | 6 | 1.0 | 1.0 | 0 | 4.9 s |

Source files: `20261211T165151-it-ops-ollama_qwen2.5_7b-instruct-vector-k8.json`, `20261211T165153-it-ops-ollama_qwen2.5_7b-instruct-keyword-k8.json`, `20261211T165158-qhse-ollama_qwen2.5_7b-instruct-vector-k8.json`, `20261211T165159-qhse-ollama_qwen2.5_7b-instruct-keyword-k8.json`, `20261211T170229-it-ops-ollama_qwen2.5_7b-instruct-hybrid-k8.json`, `20261211T191505-qhse-ollama_qwen2.5_7b-instruct-hybrid-k8.json`, `20261212T082543-it-ops-ollama_qwen2.5_3b-instruct-hybrid-k8.json`, `20261212T084853-qhse-ollama_qwen2.5_3b-instruct-hybrid-k8.json`, `20261212T085824-it-ops-gemini_gemini-3.5-flash-lite-hybrid-k8.json`, `20261212T090836-qhse-gemini_gemini-3.5-flash-lite-hybrid-k8.json`, `20261212T110518-it-ops-ollama_qwen2.5_7b-instruct-hybrid-k8.json`, `20261212T111518-qhse-ollama_qwen2.5_7b-instruct-hybrid-k8.json`, `20261212T112459-it-ops-ollama_qwen2.5_3b-instruct-hybrid-k8.json`, `20261212T113516-qhse-ollama_qwen2.5_3b-instruct-hybrid-k8.json`, `20261212T121434-it-ops-gemini_gemini-3.5-flash-lite-hybrid-k8.json`, `20261212T122113-it-ops-ollama_qwen2.5_7b-instruct-hybrid-k8.json`, `20261212T122219-qhse-gemini_gemini-3.5-flash-lite-hybrid-k8.json`, `20261212T122757-it-ops-gemini_gemini-3.5-flash-lite-hybrid-k8.json`, `20261212T123230-qhse-gemini_gemini-3.5-flash-lite-hybrid-k8.json`, `20261212T123508-qhse-ollama_qwen2.5_7b-instruct-hybrid-k8.json`, `20261212T124147-it-ops-ollama_qwen2.5_7b-instruct-hybrid-k8.json`, `20261212T125157-qhse-ollama_qwen2.5_7b-instruct-hybrid-k8.json`, `20261214T002153-it-ops-gemini_gemini-3.5-flash-lite-hybrid-k8.json`, `20261214T002246-qhse-gemini_gemini-3.5-flash-lite-hybrid-k8.json`
