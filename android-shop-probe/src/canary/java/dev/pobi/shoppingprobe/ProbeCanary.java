package dev.pobi.shoppingprobe;

import android.app.Activity;
import android.app.Instrumentation;
import android.app.UiAutomation;
import android.content.Intent;
import android.os.Bundle;
import org.json.JSONObject;

/** Exercises the shipping reader against real native Views in a separate test APK. */
public class ProbeCanary extends Instrumentation {
    @Override public void onCreate(Bundle args) { super.onCreate(args); start(); }

    @Override public void onStart() {
        Bundle result = new Bundle();
        try {
            Intent open = new Intent(getTargetContext(), FixtureActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            FixtureActivity screen = (FixtureActivity) startActivitySync(open);
            UiAutomation ui = getUiAutomation();
            String pkg = getTargetContext().getPackageName();
            int checked = 0;
            for (String mode : new String[]{"normal", "finance", "split", "wrong-day", "wow", "daily", "auth",
                    "package", "separate-cards", "nested-cards"}) {
                runOnMainSync(() -> screen.show(mode));
                waitForIdleSync();
                ui.waitForIdle(150, 2500);
                String shop = "wow".equals(mode) ? "coupang" : "toss";
                JSONObject found = ShopProbe.readStable(ui, pkg, shop);
                if ("normal".equals(mode) || "wow".equals(mode) || "daily".equals(mode) || "package".equals(mode)) {
                    String expectedName = "package".equals(mode) ? "시험 세제 1L × 2개" : "시험 세제";
                    if (found == null || !shop.equals(found.getString("shop"))
                            || found.getJSONArray("items").length() != 1
                            || found.getJSONArray("items").getJSONObject(0).getInt("price") != 4900
                            || !expectedName.equals(found.getJSONArray("items").getJSONObject(0).getString("name"))
                            || ("wow".equals(mode) != "wow".equals(found.optString("price_condition"))))
                        throw new AssertionError(mode);
                } else if (found != null) throw new AssertionError(mode);
                checked++;
            }
            if (ShopProbe.readStable(ui, "com.coupang.mobile", "coupang") != null)
                throw new AssertionError("unrelated foreground");
            checked++;
            for (String mode : new String[]{"nav-generic", "nav-role"}) {
                runOnMainSync(() -> screen.show(mode));
                waitForIdleSync();
                ui.waitForIdle(150, 2500);
                boolean entered = ShopProbe.enterShoppingTab(ui, pkg);
                if (entered != mode.equals("nav-role")) throw new AssertionError(mode);
                ui.waitForIdle(150, 2500);
                if (entered && ShopProbe.readStable(ui, pkg, "toss") == null)
                    throw new AssertionError("tab did not open");
                checked++;
            }
            String query = "삼다수 1.5L";
            for (String mode : new String[]{"search-direct", "search-open", "search-wow", "search-finance",
                    "search-auth", "search-wrong-field", "search-stale", "search-password-overlay", "search-ambiguous-submit", "search-ime",
                    "search-edited-results", "search-foreign-promo", "search-ignored-input"}) {
                runOnMainSync(() -> screen.show(mode));
                waitForIdleSync();
                ui.waitForIdle(150, 2500);
                String shop = mode.equals("search-wow") ? "coupang" : "toss";
                for (String step : new String[]{"open", "type", "verify", "submit", "read"}) {
                    Bundle report = new Bundle();
                    // Invoke the shipping probe entry point for each lease-checked action.
                    ShopProbe.searchStep(ui, pkg, shop, query, step, report);
                    ui.waitForIdle(150, 2500);
                    boolean blocked = mode.equals("search-finance") || mode.equals("search-auth")
                        || mode.equals("search-wrong-field") || mode.equals("search-foreign-promo");
                    String status = report.getString("pobi_shop_status");
                    if (!step.equals("read") && (report.size() > 1 || report.containsKey("pobi_shop")
                            || (status != null && !status.matches("search_[a-z_]+"))))
                        throw new AssertionError("unexpected pre-result payload");
                    if (mode.equals("search-ignored-input")) {
                        if ((step.equals("type") && !"search_typed".equals(status))
                                || "search_verified".equals(status) || "search_submitted".equals(status)
                                || screen.submitted != null || report.containsKey("pobi_shop"))
                            throw new AssertionError("ignored input advanced");
                    } else if (blocked) {
                        if (screen.submitted != null || screen.unsafeActions != 0
                                || report.containsKey("pobi_shop") || "search_typed".equals(status) || "search_verified".equals(status))
                            throw new AssertionError(mode + " acted");
                    } else if (step.equals("verify") && !"search_verified".equals(status)) {
                        throw new AssertionError(mode + " missing field readback");
                    } else if (mode.equals("search-ambiguous-submit")) {
                        if (screen.submitted != null || screen.unsafeActions != 0 || report.containsKey("pobi_shop")
                                || "search_submitted".equals(report.getString("pobi_shop_status")))
                            throw new AssertionError("ambiguous search action");
                    } else if (step.equals("submit") && !query.equals(screen.submitted)) {
                        throw new AssertionError(mode + " did not submit requested query");
                    } else if (step.equals("read")) {
                        if (mode.equals("search-stale") || mode.equals("search-password-overlay") || mode.equals("search-edited-results")) {
                            if (report.containsKey("pobi_shop")) throw new AssertionError(mode + " leaked results");
                        } else {
                            String encoded = report.getString("pobi_shop");
                            if (encoded == null) throw new AssertionError(mode + " missing result");
                            JSONObject proof = new JSONObject(new String(android.util.Base64.decode(encoded,
                                android.util.Base64.URL_SAFE), java.nio.charset.StandardCharsets.UTF_8));
                            if (!query.equals(proof.getString("product_query"))
                                    || proof.getJSONArray("items").length() != 1
                                    || !proof.getJSONArray("items").getJSONObject(0).getString("name").equals("삼다수 1.5L × 2개")
                                    || mode.equals("search-wow") != "wow".equals(proof.optString("price_condition")))
                                throw new AssertionError(mode + " wrong scope or condition");
                        }
                    }
                }
                checked++;
            }
            result.putInt("passed", checked);
            finish(Activity.RESULT_OK, result);
        } catch (Throwable e) {
            result.putString("failed", String.valueOf(e));
            finish(Activity.RESULT_CANCELED, result);
        }
    }
}
