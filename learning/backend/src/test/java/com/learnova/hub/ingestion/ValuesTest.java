package com.learnova.hub.ingestion;

import static org.assertj.core.api.Assertions.assertThat;

import java.math.BigDecimal;
import java.time.LocalDate;
import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.Test;

class ValuesTest {

  @Test
  void datesOfEachSource() {
    assertThat(Values.isoDate("2019-12-03 00:00:00")).isEqualTo(LocalDate.of(2019, 12, 3));
    assertThat(Values.dmyDate("15/12/2023 15:29")).isEqualTo(LocalDate.of(2023, 12, 15));
    assertThat(Values.dmyDate("16/11/2023")).isEqualTo(LocalDate.of(2023, 11, 16));
    assertThat(Values.usShortDate("10/23/26, 8:18 AM")).isEqualTo(LocalDate.of(2026, 10, 23));
    assertThat(Values.dmyDate("not a date")).isNull();
    assertThat(Values.isoDate(null)).isNull();
  }

  @Test
  void missingIsNotZero() {
    assertThat(Values.decimal(null)).isNull();
    assertThat(Values.decimal("0")).isEqualByComparingTo(BigDecimal.ZERO);
    assertThat(Values.decimal("100%")).isEqualByComparingTo("100");
    assertThat(Values.decimal("1,249")).isNull(); // The caller decides how to read separators.
  }

  @Test
  void booleansAndEmails() {
    assertThat(Values.bool("True")).isTrue();
    assertThat(Values.bool("False")).isFalse();
    assertThat(Values.bool("maybe")).isNull();
    assertThat(Values.email("  Ana.Silva@Example.Invalid ")).isEqualTo("ana.silva@example.invalid");
    assertThat(Values.email(" ")).isNull();
  }

  @Test
  void bothH2MigrationsApply() {
    Flyway flyway = Flyway.configure()
        .dataSource("jdbc:h2:mem:migrations;MODE=PostgreSQL;DB_CLOSE_DELAY=-1", "sa", "")
        .locations("classpath:db/migration-h2")
        .load();
    assertThat(flyway.migrate().migrationsExecuted).isEqualTo(4);
  }
}
