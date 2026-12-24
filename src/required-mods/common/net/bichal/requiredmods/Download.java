package net.bichal.requiredmods;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.util.HexFormat;

/** A file on its way to the mods folder, where it only gets if it is the very file this mod was built with. */
final class Download {

    enum State { WAITING, RUNNING, DONE, FAILED }

    private final RequiredMod mod;
    private volatile State state = State.WAITING;
    private volatile long received;
    private volatile String problem = "";

    Download(RequiredMod mod) {
        this.mod = mod;
    }

    State state() {
        return state;
    }

    int percent() {
        return (int) Math.min(100, received * 100 / Math.max(1, mod.size()));
    }

    /** Why it failed. */
    String problem() {
        return problem;
    }

    /** Begins, or begins again after a failure, on a thread of its own. */
    void start(Path folder) {
        if (state == State.RUNNING || state == State.DONE) {
            return;
        }
        received = 0;
        state = State.RUNNING;
        Thread thread = new Thread(() -> run(folder), "Download of " + mod.name());
        thread.setDaemon(true);
        thread.start();
    }

    void run(Path folder) {
        try {
            fetch(folder);
            state = State.DONE;
        } catch (IOException | InterruptedException | RuntimeException e) {
            // Of the others, the name says more than the message, which can be just the path.
            problem = e.getClass() == IOException.class ? e.getMessage() : e.getClass().getSimpleName() + (e.getMessage() == null ? "" : ": " + e.getMessage());
            state = State.FAILED;
        }
    }

    private void fetch(Path folder) throws IOException, InterruptedException {
        Files.createDirectories(folder);
        // Not a .jar until it is whole, so that no loader takes half a file for a mod.
        Path part = folder.resolve(mod.file() + ".part");
        try (HttpClient client = HttpClient.newBuilder().followRedirects(HttpClient.Redirect.NORMAL).connectTimeout(Duration.ofSeconds(20)).build()) {
            HttpResponse<InputStream> response = client.send(
                    HttpRequest.newBuilder(URI.create(mod.url())).timeout(Duration.ofSeconds(30)).build(), HttpResponse.BodyHandlers.ofInputStream());
            try (InputStream in = response.body()) {
                if (response.statusCode() != 200) {
                    throw new IOException("HTTP " + response.statusCode());
                }
                if (!save(in, part).equals(mod.sha256())) {
                    throw new IOException("not the file it should be");
                }
            }
            Files.move(part, folder.resolve(mod.file()), StandardCopyOption.REPLACE_EXISTING);
        } finally {
            Files.deleteIfExists(part);
        }
    }

    /** The SHA-256 of what it saved, which is no more than the file should have. */
    private String save(InputStream in, Path to) throws IOException {
        MessageDigest sha256;
        try {
            sha256 = MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e); // every Java has it
        }
        byte[] buffer = new byte[1 << 16];
        try (OutputStream out = Files.newOutputStream(to)) {
            for (int read; received <= mod.size() && (read = in.read(buffer)) >= 0; received += read) {
                sha256.update(buffer, 0, read);
                out.write(buffer, 0, read);
            }
        }
        return HexFormat.of().formatHex(sha256.digest());
    }
}
