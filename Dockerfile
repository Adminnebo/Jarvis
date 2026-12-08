FROM python:3.12-slim
WORKDIR /app
# ffmpeg recorta un trozo de cada voz en las reuniones presenciales (reuniones_voces.py).
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# Al desplegar: las conexiones en vivo (/eventos) no dejan apagar; 3 s y se cortan
# (antes Docker esperaba 10 s y lo mataba, y todo ese rato Jarvis no contestaba).
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*", "--timeout-graceful-shutdown", "3"]
