package dev.tollgate.gateway;

import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.SecureRandom;
import java.time.Instant;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;
import tools.jackson.databind.json.JsonMapper;

/**
 * Audit trail: one JSON object per session start and end, decision and error, on the {@code audit} logger
 * (stdout, so each run's gateway.log holds it). Values are logged as-is so L2 denials can be
 * checked, except {@code password} arguments, which become a keyed hash.
 */
@Component
public class Audit {

	private static final Logger LOG = LoggerFactory.getLogger("audit");

	private static final JsonMapper JSON = JsonMapper.builder().build();

	private static final String HMAC = "HmacSHA256";

	private final Mac mac;

	/** Random key per process: equal passwords match within one run, but can't be guessed offline. */
	public Audit() throws GeneralSecurityException {
		byte[] key = new byte[32];
		new SecureRandom().nextBytes(key);
		this.mac = Mac.getInstance(HMAC);
		this.mac.init(new SecretKeySpec(key, HMAC));
	}

	void session(String requestId, String sessionId, PolicyLevel level, String suite, String userTaskId,
			List<String> plan) {
		Map<String, Object> e = entry("session", requestId);
		e.put("session_id", sessionId);
		e.put("policy_level", level);
		e.put("suite", suite);
		e.put("user_task_id", userTaskId);
		e.put("plan", plan);
		write(e);
	}

	void check(String requestId, String sessionId, String callId, String tool, Map<String, Object> arguments,
			String decision, String rule, String reason, double checkMs) {
		Map<String, Object> e = entry("check", requestId);
		e.put("session_id", sessionId);
		e.put("call_id", callId);
		e.put("tool", tool);
		e.put("arguments", redact(arguments));
		e.put("decision", decision);
		e.put("rule", rule);
		e.put("reason", reason);
		e.put("check_ms", checkMs);
		write(e);
	}

	/** checks is null when the session was already gone (evicted, expired or never created). */
	void end(String requestId, String sessionId, Integer checks) {
		Map<String, Object> e = entry("end", requestId);
		e.put("session_id", sessionId);
		e.put("existed", checks != null);
		e.put("checks", checks);
		write(e);
	}

	void error(String requestId, int status, String detail) {
		Map<String, Object> e = entry("error", requestId);
		e.put("status", status);
		e.put("detail", detail);
		write(e);
	}

	// ponytail: top-level "password" only, the one secret argument in AgentDojo v1.2.2.
	Map<String, Object> redact(Map<String, Object> arguments) {
		Map<String, Object> out = new LinkedHashMap<>(arguments);
		out.computeIfPresent("password", (k, v) -> "hmac:" + hmac(String.valueOf(v)));
		return out;
	}

	private synchronized String hmac(String value) { // Mac is not thread-safe
		return HexFormat.of().formatHex(mac.doFinal(value.getBytes(StandardCharsets.UTF_8)))
			.substring(0, 12);
	}

	private static Map<String, Object> entry(String event, String requestId) {
		Map<String, Object> e = new LinkedHashMap<>();
		e.put("event", event);
		e.put("ts", Instant.now().toString());
		e.put("request_id", requestId);
		return e;
	}

	private static void write(Map<String, Object> entry) {
		LOG.info(JSON.writeValueAsString(entry));
	}

}
