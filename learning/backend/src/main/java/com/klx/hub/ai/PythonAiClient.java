package com.klx.hub.ai;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.Duration;
import java.util.Map;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.MediaType;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

/**
 * Calls the AI service's chat endpoint with the user's own session token, which the AI service
 * forwards to this backend's agent API. Only {@code /api/ai/chat} of the AI service is called,
 * and the AI service never calls this backend's AI endpoints, so requests cannot loop.
 */
@Component
public class PythonAiClient {
  public static final String CHAT_PATH = "/api/ai/chat";

  private final RestClient http;
  private final ObjectMapper json = new ObjectMapper();

  public PythonAiClient(@Value("${klx.ai.service-url}") String baseUrl,
                        @Value("${klx.ai.timeout-seconds}") long timeoutSeconds) {
    SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
    factory.setConnectTimeout(Duration.ofSeconds(Math.min(5, timeoutSeconds)));
    factory.setReadTimeout(Duration.ofSeconds(timeoutSeconds));
    this.http = RestClient.builder().baseUrl(baseUrl).requestFactory(factory).build();
  }

  /** Why a call gave no usable answer. */
  public enum Failure { UNAVAILABLE, TIMEOUT, INVALID_RESPONSE, UNAUTHORIZED, FORBIDDEN, REJECTED, MODEL_UNAVAILABLE }

  public static final class AiServiceException extends RuntimeException {
    private final Failure failure;
    private final int status;

    AiServiceException(Failure failure, int status) {
      super(failure.name());
      this.failure = failure;
      this.status = status;
    }

    public Failure failure() {
      return failure;
    }

    public int status() {
      return status;
    }

    /** Availability problems, for which the deterministic fallback may answer instead. */
    public boolean allowsFallback() {
      return failure == Failure.UNAVAILABLE || failure == Failure.TIMEOUT
          || failure == Failure.INVALID_RESPONSE || failure == Failure.MODEL_UNAVAILABLE;
    }
  }

  public JsonNode chat(String question, String bearerToken, String correlationId) {
    try {
      String body = http.post().uri(CHAT_PATH)
          .contentType(MediaType.APPLICATION_JSON)
          .header("Authorization", bearerToken)
          .header("X-Correlation-Id", correlationId)
          .body(Map.of("question", question))
          .retrieve()
          .body(String.class);
      JsonNode answer = body == null ? null : json.readTree(body);
      if (answer == null || !answer.hasNonNull("answer") || !answer.hasNonNull("overall_status")) {
        throw new AiServiceException(Failure.INVALID_RESPONSE, 200);
      }
      return answer;
    } catch (RestClientResponseException e) {
      int status = e.getStatusCode().value();
      Failure failure = switch (status) {
        case 401 -> Failure.UNAUTHORIZED;
        case 403 -> Failure.FORBIDDEN;
        // The model provider failed or is rate limited while planning.
        case 429, 502, 503, 504 -> Failure.MODEL_UNAVAILABLE;
        default -> status >= 500 ? Failure.UNAVAILABLE : Failure.REJECTED;
      };
      throw new AiServiceException(failure, status);
    } catch (ResourceAccessException e) {
      boolean timeout = e.getCause() instanceof java.net.SocketTimeoutException;
      throw new AiServiceException(timeout ? Failure.TIMEOUT : Failure.UNAVAILABLE, 0);
    } catch (com.fasterxml.jackson.core.JsonProcessingException e) {
      throw new AiServiceException(Failure.INVALID_RESPONSE, 200);
    } catch (org.springframework.web.client.RestClientException e) {
      // A dropped connection or an unreadable body: the service is not usable now.
      throw new AiServiceException(Failure.UNAVAILABLE, 0);
    }
  }
}
