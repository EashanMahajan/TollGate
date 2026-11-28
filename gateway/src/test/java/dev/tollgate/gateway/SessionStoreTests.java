package dev.tollgate.gateway;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;

import java.time.Duration;
import java.util.concurrent.atomic.AtomicLong;

import org.junit.jupiter.api.Test;

class SessionStoreTests {

	private final AtomicLong now = new AtomicLong();

	private final SessionStore<String> store = new SessionStore<>(2, Duration.ofMinutes(30), now::get);

	@Test
	void evictsLeastRecentlyUsedPastTheCap() {
		store.put("a", "A");
		store.put("b", "B");
		store.get("a"); // a is now more recent than b
		store.put("c", "C");
		assertNull(store.get("b"));
		assertEquals("A", store.get("a"));
		assertEquals("C", store.get("c"));
	}

	@Test
	void idleSessionExpiresButUseKeepsItAlive() {
		store.put("a", "A");
		now.addAndGet(Duration.ofMinutes(29).toNanos());
		assertEquals("A", store.get("a")); // used at 29 min: the idle clock restarts
		now.addAndGet(Duration.ofMinutes(29).toNanos());
		assertEquals("A", store.get("a")); // 58 min old, but only 29 idle
		now.addAndGet(Duration.ofMinutes(31).toNanos());
		assertNull(store.get("a"));
	}

}
