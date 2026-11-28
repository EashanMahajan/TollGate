package dev.tollgate.gateway;

import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatusCode;
import org.springframework.http.ProblemDetail;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.context.request.RequestAttributes;
import org.springframework.web.context.request.WebRequest;
import org.springframework.web.servlet.mvc.method.annotation.ResponseEntityExceptionHandler;

/**
 * Errors (400 validation, 404 unknown session, 429 session cap) as RFC 9457 Problem Details,
 * each with its request ID, and each written to the audit log.
 */
@RestControllerAdvice
public class ApiErrors extends ResponseEntityExceptionHandler {

	private final Audit audit;

	public ApiErrors(Audit audit) {
		this.audit = audit;
	}

	@Override
	protected ResponseEntity<Object> createResponseEntity(Object body, HttpHeaders headers,
			HttpStatusCode statusCode, WebRequest request) {
		String requestId = (String) request.getAttribute(RequestIdFilter.ATTR, RequestAttributes.SCOPE_REQUEST);
		String detail = null;
		if (body instanceof ProblemDetail problem) {
			problem.setProperty("request_id", requestId);
			detail = problem.getDetail();
		}
		audit.error(requestId, statusCode.value(), detail);
		return super.createResponseEntity(body, headers, statusCode, request);
	}

}
