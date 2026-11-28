package dev.tollgate.gateway;

import java.io.IOException;
import java.util.UUID;
import java.util.regex.Pattern;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;

import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * Gives every request an ID: the caller's {@code X-Request-Id} if well-formed, else a new UUID.
 * Echoed in the response header; read by the controller, error handler and audit log.
 */
@Component
public class RequestIdFilter extends OncePerRequestFilter {

	public static final String HEADER = "X-Request-Id";

	public static final String ATTR = "tollgate.requestId";

	// Caller-supplied, so bounded: it goes into every audit line and error body.
	private static final Pattern VALID = Pattern.compile("[A-Za-z0-9:._-]{1,128}");

	@Override
	protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
			throws ServletException, IOException {
		String id = request.getHeader(HEADER);
		if (id == null || !VALID.matcher(id).matches()) {
			id = UUID.randomUUID().toString();
		}
		request.setAttribute(ATTR, id);
		response.setHeader(HEADER, id);
		chain.doFilter(request, response);
	}

}
