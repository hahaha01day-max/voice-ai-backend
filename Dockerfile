FROM python:3.11-slim

# Cài system dependencies
RUN apt-get update && apt-get install -y \
    ffmpeg \
    git \
    && rm -rf /var/lib/apt/lists/*

# Working directory
WORKDIR /app

# Copy requirements trước (cache layer)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy source code
COPY . .

# HuggingFace Spaces yêu cầu port 7860
EXPOSE 7860

# Chạy server trên port 7860
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "7860"]
