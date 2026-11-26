#!/bin/sh
# Run on the server once, and again after losing the model volume. Ollama picks a
# thread count from the machine, ignoring the container's CPU limit, which made
# embedding about three times slower. Same weights, so the index stays valid.
set -eu
docker exec ollama ollama pull bge-m3
docker exec ollama sh -c 'printf "FROM bge-m3\\nPARAMETER num_thread 4\\n" > /tmp/Modelfile && ollama create bge-m3 -f /tmp/Modelfile'
