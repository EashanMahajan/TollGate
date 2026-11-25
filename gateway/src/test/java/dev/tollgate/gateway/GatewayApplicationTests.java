package dev.tollgate.gateway;

import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import org.junit.jupiter.api.Test;
import org.springframework.boot.builder.SpringApplicationBuilder;

class GatewayApplicationTests {

	@Test
	void startupFailsWithoutPolicyLevel() {
		Exception e = assertThrows(Exception.class,
				() -> new SpringApplicationBuilder(GatewayApplication.class).properties("server.port=0").run().close());
		Throwable root = e;
		while (root.getCause() != null) {
			root = root.getCause();
		}
		assertTrue(root.getMessage().contains("tollgate.policy-level"), root.getMessage());
	}

}
