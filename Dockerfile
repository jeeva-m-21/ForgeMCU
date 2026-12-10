FROM python:3.12-slim

# gcc builds host unit tests; add gcc-arm-none-eabi for STM32/nRF cross-compilation checks.
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev cppcheck \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 10001 forge && mkdir -p /data && chown forge:forge /data
WORKDIR /app
COPY pyproject.toml README.md ./
COPY forgemcu ./forgemcu
COPY rag_docs ./rag_docs
COPY examples ./examples
RUN pip install --no-cache-dir .

USER forge
ENV FORGEMCU_OUTPUT_DIR=/data/output \
    FORGEMCU_RAG_DIR=/app/rag_docs
VOLUME ["/data"]
EXPOSE 8000
CMD ["python", "-m", "forgemcu", "serve", "--host", "0.0.0.0", "--port", "8000"]
