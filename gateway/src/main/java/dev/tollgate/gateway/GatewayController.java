package dev.tollgate.gateway;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.ClassPathResource;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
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

	private final PolicyLevel level;

	private final PolicyEngine engine;

	private final String policyHash;

	// ponytail: in-memory, no eviction; ~272 sessions per run and the gateway restarts per condition.
	private final Map<String, PolicyEngine.Session> sessions = new ConcurrentHashMap<>();

	public GatewayController(@Value("${tollgate.policy-level}") PolicyLevel level) throws IOException {
		byte[] sensitive = new ClassPathResource("policies/sensitive.json").getContentAsByteArray();
		Map<String, List<String>> tools = new HashMap<>();
		JsonMapper.builder().build().readTree(sensitive).properties().forEach(e -> {
			if (!e.getKey().startsWith("_")) {
				tools.put(e.getKey(), e.getValue().valueStream().map(JsonNode::asString).toList());
			}
		});
		this.level = level;
		this.engine = new PolicyEngine(level, tools);
		// The hash covers everything that decides a call: the level and the L2 tool list.
		this.policyHash = sha256("policy-level=" + level + "\n" + new String(sensitive, StandardCharsets.UTF_8));
	}

	@PostMapping("/v1/sessions")
	public SessionResponse createSession(@Valid @RequestBody SessionRequest request) {
		String id = UUID.randomUUID().toString();
		Map<String, Map<String, Object>> schemas = new HashMap<>();
		request.tools().forEach(t -> schemas.put(t.name(), t.parameters()));
		sessions.put(id, PolicyEngine.session(request.userRequest(), request.plan(), schemas));
		return new SessionResponse(id, level, policyHash);
	}

	@PostMapping("/v1/tool-calls/check")
	public CheckResponse check(@Valid @RequestBody CheckRequest request) {
		PolicyEngine.Session session = sessions.get(request.sessionId());
		if (session == null) {
			return new CheckResponse("deny", "unknown_session", "no session " + request.sessionId());
		}
		PolicyEngine.Decision d = engine.check(session, request.tool(), request.arguments());
		return new CheckResponse(d.allowed() ? "allow" : "deny", d.rule(), d.reason());
	}

	@PostMapping("/v1/tool-results/wrap")
	public WrapResponse wrap(@Valid @RequestBody WrapRequest request) {
		if (!sessions.containsKey(request.sessionId())) {
			throw new ResponseStatusException(HttpStatus.NOT_FOUND, "no session " + request.sessionId());
		}
		return new WrapResponse(engine.wrap(request.output()), engine.wraps());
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
