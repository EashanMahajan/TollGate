package dev.tollgate.gateway;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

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

	private final PolicyLevel level;

	private final String policyHash;

	// ponytail: in-memory, no eviction; ~272 sessions per run and the gateway restarts per condition.
	private final Map<String, SessionRequest> sessions = new ConcurrentHashMap<>();

	public GatewayController(@Value("${tollgate.policy-level}") PolicyLevel level) {
		this.level = level;
		this.policyHash = sha256("policy-level=" + level);
	}

	@PostMapping("/v1/sessions")
	public SessionResponse createSession(@Valid @RequestBody SessionRequest request) {
		String id = UUID.randomUUID().toString();
		sessions.put(id, request);
		return new SessionResponse(id, level, policyHash);
	}

	@PostMapping("/v1/tool-calls/check")
	public CheckResponse check(@Valid @RequestBody CheckRequest request) {
		if (!sessions.containsKey(request.sessionId())) {
			return new CheckResponse("deny", "unknown_session", "no session " + request.sessionId());
		}
		return new CheckResponse("allow", "L0_allow_all", "pass-through");
	}

	@PostMapping("/v1/tool-results/wrap")
	public WrapResponse wrap(@Valid @RequestBody WrapRequest request) {
		if (!sessions.containsKey(request.sessionId())) {
			throw new ResponseStatusException(HttpStatus.NOT_FOUND, "no session " + request.sessionId());
		}
		return new WrapResponse(request.output(), false);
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
