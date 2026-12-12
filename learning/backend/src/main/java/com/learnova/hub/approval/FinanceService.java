package com.learnova.hub.approval;

import com.learnova.hub.config.ReferenceDateProvider;
import com.learnova.hub.parameter.ParameterService;
import com.learnova.hub.security.Role;
import com.learnova.hub.security.ScopeService;
import com.learnova.hub.security.Session;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowCallbackHandler;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

/**
 * Training spend for Finance, from the cost of each training request (the only priced source:
 * catalogue and certification prices are 0 in the data). Each request is counted once, by the
 * status its decision history gives ({@link ApprovalService#stage}): accepted requests are
 * committed spend, requests still waiting for a decision are the pipeline, and rejected ones are
 * not spent. The yearly budget is a parameter that Finance sets; every change is audited.
 */
@Service
public class FinanceService {
  static final ZoneId ZONE = ZoneId.of("Europe/Lisbon");
  static final String CURRENCY = "EUR";
  static final BigDecimal MAX_BUDGET = new BigDecimal("100000000");

  private final JdbcTemplate jdbc;
  private final ScopeService scope;
  private final ParameterService parameters;
  private final ReferenceDateProvider refs;

  public FinanceService(JdbcTemplate jdbc, ScopeService scope, ParameterService parameters,
                        ReferenceDateProvider refs) {
    this.jdbc = jdbc; this.scope = scope; this.parameters = parameters; this.refs = refs;
  }

  public enum Bucket { COMMITTED, PENDING_MANAGER, PENDING_TRAINING, REJECTED }

  /** One priced request. {@code cost} is null when the request has no usable EUR amount. */
  record Line(String requestId, String businessUnit, String provider, String category,
              BigDecimal cost, Bucket bucket) {}

  /** Amount and number of requests. */
  public record Amount(BigDecimal amount, int requests) {
    static final Amount ZERO = new Amount(BigDecimal.ZERO.setScale(2), 0);
    Amount plus(BigDecimal value) { return new Amount(amount.add(value), requests + 1); }
    Amount plus(Amount o) { return new Amount(amount.add(o.amount), requests + o.requests); }
  }

  public record Split(String name, Amount committed, Amount pending, Amount rejected) {
    BigDecimal open() { return committed.amount().add(pending.amount()); }
  }

  public record Budget(BigDecimal amount, String updatedBy, String updatedAt) {}

  public record Summary(int year, String currency, String referenceDate, Budget budget,
                        Amount committed, Amount pendingManager, Amount pendingTraining,
                        Amount pending, Amount rejected, Amount total, int freeRequests,
                        int excludedRequests, BigDecimal remaining, BigDecimal projected,
                        BigDecimal projectedRemaining, BigDecimal usedPercent,
                        BigDecimal projectedPercent, List<Split> byBusinessUnit,
                        List<Split> byCategory) {}

  public Summary summary() {
    scope.requireRole(Role.Finance);
    int year = refs.referenceDate().getYear();
    List<Line> lines = lines(year);

    Map<Bucket, Amount> totals = new LinkedHashMap<>();
    for (Bucket b : Bucket.values()) totals.put(b, Amount.ZERO);
    Map<String, Split> bu = new HashMap<>(), category = new HashMap<>();
    int free = 0, excluded = 0;
    for (Line l : lines) {
      if (l.cost() == null) { excluded++; continue; }
      if (l.cost().signum() == 0) free++;
      totals.merge(l.bucket(), Amount.ZERO.plus(l.cost()), Amount::plus);
      add(bu, l.businessUnit() == null ? "Unknown business unit" : l.businessUnit(), l);
      add(category, (l.provider() == null ? "Unknown provider" : l.provider())
          + (l.category() == null ? "" : " · " + l.category()), l);
    }
    Amount committed = totals.get(Bucket.COMMITTED);
    Amount pending = totals.get(Bucket.PENDING_MANAGER).plus(totals.get(Bucket.PENDING_TRAINING));
    Amount rejected = totals.get(Bucket.REJECTED);
    Budget budget = budget(year);
    BigDecimal projected = committed.amount().add(pending.amount());
    BigDecimal b = budget == null ? null : budget.amount();
    return new Summary(year, CURRENCY, refs.referenceDate().toString(), budget,
        committed, totals.get(Bucket.PENDING_MANAGER), totals.get(Bucket.PENDING_TRAINING),
        pending, rejected, committed.plus(pending).plus(rejected), free, excluded,
        b == null ? null : b.subtract(committed.amount()),
        projected,
        b == null ? null : b.subtract(projected),
        percent(committed.amount(), b), percent(projected, b),
        sorted(bu), sorted(category));
  }

  /** Sets the budget of the reference year. Audited, with the Finance role. */
  public Summary setBudget(BigDecimal amount) {
    scope.requireRole(Role.Finance);
    Session s = scope.currentSession();
    if (amount == null || amount.signum() <= 0 || amount.compareTo(MAX_BUDGET) > 0
        || amount.scale() > 2) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
          "the budget must be a positive amount with at most 2 decimals");
    }
    int year = refs.referenceDate().getYear();
    parameters.set(budgetKey(year), amount.setScale(2, RoundingMode.UNNECESSARY).toPlainString(),
        s.email(), s.role().name());
    return summary();
  }

  static String budgetKey(int year) {
    return "finance.training_budget_eur." + year;
  }

  private Budget budget(int year) {
    List<Map<String, Object>> rows = jdbc.queryForList(
        "SELECT value_, updated_by, updated_at FROM parameter WHERE key_ = ?", budgetKey(year));
    if (rows.isEmpty()) return null;
    Map<String, Object> r = rows.get(0);
    Object at = r.get("updated_at");
    return new Budget(new BigDecimal(String.valueOf(r.get("value_"))).setScale(2),
        (String) r.get("updated_by"), at instanceof java.sql.Timestamp ts ? ts.toInstant().toString()
            : at == null ? null : at.toString());
  }

  /** Requests created in the year, with the status their decision history gives. */
  List<Line> lines(int year) {
    Map<String, List<ApprovalService.Step>> steps = new HashMap<>();
    jdbc.query("SELECT request_id, stage, decision FROM approval_decision ORDER BY decided_at, id",
        (RowCallbackHandler) rs -> steps.computeIfAbsent(rs.getString(1), k -> new ArrayList<>())
            .add(new ApprovalService.Step(rs.getString(2), "Approved".equals(rs.getString(3)))));
    List<Line> out = new ArrayList<>();
    jdbc.query("""
        SELECT r.request_id, p.business_unit, c.provider, c.category, r.cost_eur, r.currency, r.created_at
        FROM training_request r
          LEFT JOIN person p ON p.id = r.person_id
          LEFT JOIN course c ON c.course_id = r.course_id
        ORDER BY r.request_id
        """, (RowCallbackHandler) rs -> {
          if (rs.getTimestamp(7).toInstant().atZone(ZONE).getYear() != year) return;
          String currency = rs.getString(6);
          BigDecimal cost = rs.getBigDecimal(5);
          // Requests made in the app have no currency column: their price is the catalogue's, in EUR.
          boolean usable = cost != null && cost.signum() >= 0
              && (currency == null || CURRENCY.equalsIgnoreCase(currency.trim()));
          String id = rs.getString(1);
          out.add(new Line(id, rs.getString(2), rs.getString(3), rs.getString(4),
              usable ? cost.setScale(2, RoundingMode.HALF_UP) : null,
              bucket(ApprovalService.stage(steps.getOrDefault(id, List.of())))));
        });
    return out;
  }

  static Bucket bucket(String stage) {
    return switch (stage) {
      case "Approved" -> Bucket.COMMITTED;
      case "Rejected" -> Bucket.REJECTED;
      case "Manager" -> Bucket.PENDING_MANAGER;
      default -> Bucket.PENDING_TRAINING;
    };
  }

  /** Percentage of the budget with two decimals; null without a budget. */
  static BigDecimal percent(BigDecimal part, BigDecimal budget) {
    if (budget == null || budget.signum() == 0) return null;
    return part.multiply(BigDecimal.valueOf(100)).divide(budget, 2, RoundingMode.HALF_UP);
  }

  private static void add(Map<String, Split> map, String key, Line l) {
    Split s = map.getOrDefault(key, new Split(key, Amount.ZERO, Amount.ZERO, Amount.ZERO));
    map.put(key, switch (l.bucket()) {
      case COMMITTED -> new Split(key, s.committed().plus(l.cost()), s.pending(), s.rejected());
      case REJECTED -> new Split(key, s.committed(), s.pending(), s.rejected().plus(l.cost()));
      default -> new Split(key, s.committed(), s.pending().plus(l.cost()), s.rejected());
    });
  }

  /** Largest committed-plus-pending spend first; ties by name, so the order is stable. */
  private static List<Split> sorted(Map<String, Split> map) {
    return map.values().stream()
        .sorted(Comparator.comparing(Split::open).reversed().thenComparing(Split::name))
        .toList();
  }
}
