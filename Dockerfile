FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app.py .
COPY templates/ templates/

CMD ["flask","--app","app","run","--host=0.0.0.0","--port=5000"]