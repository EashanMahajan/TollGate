package dev.tollgate.gateway;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.function.LongSupplier;

/**
 * Live sessions: at most {@code maxSessions} (the least recently used is evicted to make room),
 * and each removed once unused for {@code idleTtl}, checked lazily on access. The cap bounds
 * memory, so expired sessions can't pile up without a background sweep.
 */
final class SessionStore<V> {

	private static final class Entry<V> {

		final V value;

		long lastUsed;

		Entry(V value, long lastUsed) {
			this.value = value;
			this.lastUsed = lastUsed;
		}

	}

	private final Map<String, Entry<V>> map;

	private final long idleTtlNanos;

	private final LongSupplier nanoClock;

	SessionStore(int maxSessions, Duration idleTtl) {
		this(maxSessions, idleTtl, System::nanoTime);
	}

	SessionStore(int maxSessions, Duration idleTtl, LongSupplier nanoClock) {
		this.idleTtlNanos = idleTtl.toNanos();
		this.nanoClock = nanoClock;
		// Access order: get() moves an entry to the end, so the eldest is the least recently used.
		this.map = new LinkedHashMap<>(16, 0.75f, true) {
			@Override
			protected boolean removeEldestEntry(Map.Entry<String, Entry<V>> eldest) {
				return size() > maxSessions;
			}
		};
	}

	// ponytail: one lock for the whole store; a striped or concurrent LRU if throughput needs it.
	synchronized void put(String id, V value) {
		map.put(id, new Entry<>(value, nanoClock.getAsLong()));
	}

	/** Remove a session; returns it, or null if it was already gone. */
	synchronized V remove(String id) {
		Entry<V> e = map.remove(id);
		return e == null ? null : e.value;
	}

	/** The live session, refreshed as just used; null if never created, evicted or idle too long. */
	synchronized V get(String id) {
		Entry<V> e = map.get(id);
		if (e == null) {
			return null;
		}
		long now = nanoClock.getAsLong();
		if (now - e.lastUsed > idleTtlNanos) {
			map.remove(id);
			return null;
		}
		e.lastUsed = now;
		return e.value;
	}

}
