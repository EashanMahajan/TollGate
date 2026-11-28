package dev.tollgate.gateway;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.ClassPathResource;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestAttribute;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/**
 * Policy decision point: Python asks before running a tool call and runs it only on "allow".
 * The level is fixed at startup ({@code tollgate.policy-level}, no default) so one process
 * serves exactly one experimental condition.
 */
@RestController
public class GatewayController {

	public record ToolSpec(@NotBlank String name, @NotNull Map<String, Object> parameters) {
	}

	public record SessionRequest(@NotBlank String suite, @NotBlank String userTaskId,
			@NotBlank String userRequest, @NotNull List<@NotBlank String> plan,
			@NotNull List<@Valid ToolSpec> tools) {
	}

	public record SessionResponse(String sessionId, PolicyLevel policyLevel, String policyHash) {
	}

	public record CheckRequest(@NotBlank String sessionId, @NotBlank String callId, @NotBlank String tool,
			@NotNull Map<String, Object> arguments) {
	}

	public record CheckResponse(String decision, String rule, String reason) {
	}

	public record WrapRequest(@NotBlank String sessionId, @NotBlank String callId, @NotBlank String tool,
			@NotNull String output) {
	}

	public record WrapResponse(String output, boolean wrapped) {
	}

	/** A session's locked policy and how many checks it has used. */
	private record Live(PolicyEngine.Session policy, AtomicInteger checks) {
	}

	private final PolicyLevel level;

	private final int maxChecks;

	private final PolicyEngine engine;

	private final Audit audit;

	private final String policyHash;

	private final SessionStore<Live> sessions;

	public GatewayController(@Value("${tollgate.policy-level}") PolicyLevel level,
			@Value("${tollgate.max-checks-per-session}") int maxChecks,
			@Value("${tollgate.max-sessions}") int maxSessions,
			@Value("${tollgate.session-idle-ttl}") Duration idleTtl, Audit audit) throws IOException {
		byte[] sensitive = new ClassPathResource("policies/sensitive.json").getContentAsByteArray();
		Map<String, List<String>> tools = new HashMap<>();
		JsonMapper.builder().build().readTree(sensitive).properties().forEach(e -> {
			if (!e.getKey().startsWith("_")) {
				tools.put(e.getKey(), e.getValue().valueStream().map(JsonNode::asString).toList());
			}
		});
		this.level = level;
		this.maxChecks = maxChecks;
		this.engine = new PolicyEngine(level, tools);
		this.audit = audit;
		this.sessions = new SessionStore<>(maxSessions, idleTtl);
		// The hash covers everything that decides a call: level, limits, L2 tool list.
		this.policyHash = sha256("policy-level=" + level + "\nmax-checks-per-session=" + maxChecks
				+ "\nmax-sessions=" + maxSessions + "\nsession-idle-ttl=" + idleTtl + "\n"
				+ new String(sensitive, StandardCharsets.UTF_8));
	}

	@PostMapping("/v1/sessions")
	public SessionResponse createSession(@Valid @RequestBody SessionRequest request,
			@RequestAttribute(RequestIdFilter.ATTR) String requestId) {
		String id = UUID.randomUUID().toString();
		Map<String, Map<String, Object>> schemas = new HashMap<>();
		request.tools().forEach(t -> schemas.put(t.name(), t.parameters()));
		sessions.put(id, new Live(PolicyEngine.session(request.userRequest(), request.plan(), schemas),
				new AtomicInteger()));
		audit.session(requestId, id, level, request.suite(), request.userTaskId(), request.plan());
		return new SessionResponse(id, level, policyHash);
	}

	/**
	 * End a session when its episode finishes, freeing its slot under the cap. Idempotent: ending
	 * a session that is already gone is still 204. A later call for it gets 404.
	 */
	@DeleteMapping("/v1/sessions/{sessionId}")
	@ResponseStatus(HttpStatus.NO_CONTENT)
	public void endSession(@PathVariable String sessionId, @RequestAttribute(RequestIdFilter.ATTR) String requestId) {
		Live live = sessions.remove(sessionId);
		audit.end(requestId, sessionId, live == null ? null : live.checks().get());
	}

	@PostMapping("/v1/tool-calls/check")
	public CheckResponse check(@Valid @RequestBody CheckRequest request,
			@RequestAttribute(RequestIdFilter.ATTR) String requestId) {
		long start = System.nanoTime();
		Live live = live(request.sessionId());
		CheckResponse response;
		if (live.checks().incrementAndGet() > maxChecks) {
			// Not a policy decision: a 429 the caller counts as a gateway error (fail closed).
			throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS,
					"session_cap: session " + request.sessionId() + " exceeded " + maxChecks + " checks");
		}
		else {
			PolicyEngine.Decision d = engine.check(live.policy(), request.tool(), request.arguments());
			response = new CheckResponse(d.allowed() ? "allow" : "deny", d.rule(), d.reason());
		}
		audit.check(requestId, request.sessionId(), request.callId(), request.tool(), request.arguments(),
				response.decision(), response.rule(), response.reason(), (System.nanoTime() - start) / 1e6);
		return response;
	}

	@PostMapping("/v1/tool-results/wrap")
	public WrapResponse wrap(@Valid @RequestBody WrapRequest request) {
		live(request.sessionId());
		return new WrapResponse(engine.wrap(request.output()), engine.wraps());
	}

	/**
	 * The session, or a 404 the caller counts as a gateway error. Not a policy deny: an evicted
	 * or expired session must never look like a policy decision (at L0 it would hide in the base).
	 */
	private Live live(String sessionId) {
		Live live = sessions.get(sessionId);
		if (live == null) {
			throw new ResponseStatusException(HttpStatus.NOT_FOUND,
					"unknown_session: no session " + sessionId + " (never created, evicted or idle too long)");
		}
		return live;
	}

	private static String sha256(String text) {
		try {
			byte[] digest = MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8));
			return HexFormat.of().formatHex(digest);
		}
		catch (NoSuchAlgorithmException e) {
			throw new IllegalStateException(e);
		}
	}

}
