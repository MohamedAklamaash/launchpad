from shared.observability.request_context import REQUEST_ID_HEADER, bound_request_id


class RequestIdMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        with bound_request_id(request.headers.get(REQUEST_ID_HEADER)) as request_id:
            request.request_id = request_id
            response = self.get_response(request)
        if not response.has_header(REQUEST_ID_HEADER):
            response[REQUEST_ID_HEADER] = request_id
        return response
