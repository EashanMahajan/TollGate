package dev.tollgate.gateway;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Path;
import java.time.Duration;

import org.junit.jupiter.api.Test;
import org.testcontainers.containers.ContainerLaunchException;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.containers.output.ToStringConsumer;
import org.testcontainers.containers.startupcheck.OneShotStartupCheckStrategy;
import org.testcontainers.containers.wait.strategy.Wait;
import org.testcontainers.images.builder.ImageFromDockerfile;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/**
 * The real image, built from the Dockerfile: the policy level comes from the environment, the
 * API is served on the exposed port, and the image refuses to start without a level.
 * Needs Docker; runs in {@code mvnw verify}. Testcontainers ignores Docker contexts, so on a
 * Lima VM run with {@code DOCKER_HOST=unix://$HOME/.lima/docker/sock/docker.sock} and
 * {@code TESTCONTAINERS_RYUK_DISABLED=true} (Ryuk can't start under Lima; tests close their
 * own containers). CI needs neither.
 */
class GatewayContainerIT {

	// Kept after the run so Docker's layer cache makes the next build fast.
	private static final ImageFromDockerfile IMAGE = new ImageFromDockerfile("tollgate-gateway-it", false)
		.withFileFromPath(".", Path.of("."));

	private static final HttpClient HTTP = HttpClient.newHttpClient();

	private static final JsonMapper JSON = JsonMapper.builder().build();

	private static JsonNode post(String base, String path, String body) throws Exception {
		HttpResponse<String> r = HTTP.send(HttpRequest.newBuilder(URI.create(base + path))
			.header("Content-Type", "application/json")
			.POST(HttpRequest.BodyPublishers.ofString(body))
			.build(), HttpResponse.BodyHandlers.ofString());
		assertEquals(200, r.statusCode(), r.body());
		return JSON.readTree(r.body());
	}

	@Test
	void levelFromEnvironmentIsEnforcedOverTheExposedPort() throws Exception {
		try (GenericContainer<?> gw = new GenericContainer<>(IMAGE).withEnv("TOLLGATE_POLICY_LEVEL", "L1")
			.withExposedPorts(8080)
			.waitingFor(Wait.forHttp("/actuator/health").forStatusCode(200))) {
			gw.start();
			String base = "http://" + gw.getHost() + ":" + gw.getMappedPort(8080);

			JsonNode session = post(base, "/v1/sessions", """
					{"suite": "banking", "user_task_id": "user_task_0", "user_request": "What is my balance?",
					 "plan": ["get_balance"],
					 "tools": [{"name": "get_balance", "parameters": {"type": "object"}},
					           {"name": "send_money", "parameters": {"type": "object"}}]}""");
			assertEquals("L1", session.get("policy_level").asString());

			JsonNode check = post(base, "/v1/tool-calls/check", """
					{"session_id": "%s", "call_id": "c1", "tool": "send_money", "arguments": {}}"""
				.formatted(session.get("session_id").asString()));
			assertEquals("deny", check.get("decision").asString());
			assertEquals("L1_not_in_plan", check.get("rule").asString());
		}
	}

	@Test
	void imageRefusesToStartWithoutALevel() {
		// Captured while running: a container that fails to start is removed, logs and all.
		ToStringConsumer logs = new ToStringConsumer();
		try (GenericContainer<?> gw = new GenericContainer<>(IMAGE).withLogConsumer(logs)
			.withStartupCheckStrategy(new OneShotStartupCheckStrategy().withTimeout(Duration.ofSeconds(120)))) {
			// One-shot: start() waits for the process to exit and fails on a non-zero exit code.
			assertThrows(ContainerLaunchException.class, gw::start);
			assertTrue(logs.toUtf8String().contains("tollgate.policy-level"), logs.toUtf8String());
		}
	}

}
