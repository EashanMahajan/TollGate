# Tollgate

Policy gateway for LLM agent tool calls. See [DESIGN.md](DESIGN.md).

## Setup

```sh
uv sync                     # Python 3.11 venv + deps (eval, analysis, training)
cd gateway && ./mvnw test   # Java 21 / Spring Boot gateway
```
