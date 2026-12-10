from rest_framework.renderers import JSONRenderer


class EventStreamErrorRenderer(JSONRenderer):
    media_type = "text/event-stream"
    format = "sse"
