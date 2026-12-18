# RAG with citations

Question: **How do I get a refund if I withdraw from the college?**

```
Here is what the college documents say about your question:
• A student who withdraws within 15 days of admission receives a refund of 90% of the tuition fee. [1]

Sources:
[1] Fee Payment and Refund Policy 2024 (FEE-2024), Section 2.1 Refund on Withdrawal, p.2
```

Each `[n]` maps to a source line giving document, section and page. The Response Reviewer re-checks every figure against the cited passage (`ground_check`), independent of any LLM.

Cited passage text:

> **[1] FEE-2024 §2.1 p.2**: A student who withdraws within 15 days of admission receives a refund of 90% of the tuition fee. No tuition fee is refunded after 30 days from admission. Application fee is never refunded.
