FROM python:3.12-slim
RUN useradd --create-home --uid 1000 stt && mkdir /models && chown stt /models
COPY requirements.txt /app/
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY server.py /app/
ENV HF_HOME=/models PYTHONUNBUFFERED=1 \
    LD_LIBRARY_PATH=/usr/local/lib/python3.12/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.12/site-packages/nvidia/cudnn/lib
USER stt
WORKDIR /app
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
