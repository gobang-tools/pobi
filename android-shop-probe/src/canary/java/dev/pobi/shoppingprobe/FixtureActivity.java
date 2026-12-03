package dev.pobi.shoppingprobe;

import android.app.Activity;
import android.os.Bundle;
import android.view.View;
import android.view.accessibility.AccessibilityNodeInfo;
import android.widget.LinearLayout;
import android.widget.EditText;
import android.widget.Button;
import android.widget.TextView;

/** Isolated test package with synthetic cards. No retailer identity or account. */
public class FixtureActivity extends Activity {
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        show("normal");
    }

    private LinearLayout column() {
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_YES);
        return layout;
    }

    private TextView label(LinearLayout parent, String value) {
        TextView text = new TextView(this);
        text.setText(value);
        text.setTextSize(19);
        parent.addView(text);
        return text;
    }

    private void card(LinearLayout section, String... lines) {
        LinearLayout row = column();
        row.setClickable(true);
        for (String line : lines) label(row, line);
        section.addView(row);
    }

    String submitted;
    int unsafeActions;

    private void search(String mode, boolean opened) {
        LinearLayout page = column();
        boolean tossFinance = mode.equals("search-finance");
        if (mode.equals("search-foreign-promo")) {
            label(page, "토스쇼핑 검색").setOnClickListener(v -> unsafeActions++);
        } else label(page, tossFinance ? "계좌" : "토스쇼핑").setSelected(true);
        if (mode.equals("search-auth")) label(page, "본인 인증").setAccessibilityHeading(true);
        if (!opened && mode.equals("search-open")) {
            Button open = new Button(this);
            open.setText("상품 검색");
            open.setOnClickListener(v -> search(mode, true));
            page.addView(open);
        } else {
            LinearLayout form = column();
            EditText field = new EditText(this);
            if (mode.equals("search-ignored-input")) {
                field.setAccessibilityDelegate(new View.AccessibilityDelegate() {
                    @Override public boolean performAccessibilityAction(View view, int action, Bundle args) {
                        if (action == AccessibilityNodeInfo.ACTION_SET_TEXT) return true;
                        return super.performAccessibilityAction(view, action, args);
                    }
                });
            }
            field.setSingleLine();
            field.setHint(mode.equals("search-wrong-field") ? "받는 사람" : "상품 검색");
            field.setShowSoftInputOnFocus(false);
            form.addView(field);
            Button submit = new Button(this);
            submit.setText("검색");
            submit.setOnClickListener(v -> {
                submitted = field.getText().toString();
                if (tossFinance || mode.equals("search-auth") || mode.equals("search-wrong-field")) unsafeActions++;
                LinearLayout results = column();
                label(results, "토스쇼핑").setSelected(true);
                LinearLayout section = column();
                String actual = mode.equals("search-stale") ? "이전 상품" : submitted;
                label(section, actual + " 검색 결과").setAccessibilityHeading(true);
                if (mode.equals("search-wow")) card(section, "삼다수", "1.5L × 2개", "4,900원", "와우할인");
                else card(section, "삼다수", "1.5L × 2개", "4,900원");
                results.addView(section);
                if (mode.equals("search-edited-results")) {
                    EditText changed = new EditText(this);
                    changed.setHint("상품 검색");
                    changed.setText("다른 검색어");
                    results.addView(changed);
                }
                if (mode.equals("search-password-overlay")) {
                    EditText password = new EditText(this);
                    password.setSingleLine();
                    password.setInputType(android.text.InputType.TYPE_CLASS_TEXT
                        | android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD);
                    results.addView(password);
                }
                card(results, "다른 구역 상품", "100원");
                setContentView(results);
            });
            if (mode.equals("search-ime") || mode.equals("search-ambiguous-submit")) {
                field.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_SEARCH);
                field.setOnEditorActionListener((editor, action, event) -> {
                    submit.performClick();
                    return true;
                });
                field.requestFocus();
            }
            if (mode.equals("search-ambiguous-submit")) {
                Button second = new Button(this);
                second.setText("검색");
                second.setOnClickListener(v -> unsafeActions++);
                form.addView(second);
            }
            if (!mode.equals("search-ime")) form.addView(submit);
            page.addView(form);
        }
        setContentView(page);
    }

    void show(String mode) {
        if (mode.startsWith("search-")) {
            submitted = null;
            search(mode, false);
            return;
        }
        LinearLayout page = column();
        label(page, "포비 합성 화면");
        if (mode.startsWith("nav-")) {
            page.addView(new View(this), new LinearLayout.LayoutParams(1, 0, 1f));
            TextView button = label(page, "쇼핑");
            button.setLayoutParams(new LinearLayout.LayoutParams(100, 72));
            button.setOnClickListener(v -> show("daily"));
            if (mode.equals("nav-role")) {
                button.setAccessibilityDelegate(new View.AccessibilityDelegate() {
                    @Override public void onInitializeAccessibilityNodeInfo(View view, AccessibilityNodeInfo node) {
                        super.onInitializeAccessibilityNodeInfo(view, node);
                        node.setClassName("android.app.ActionBar$Tab");
                    }
                });
            }
            setContentView(page);
            return;
        }
        label(page, "토스쇼핑").setSelected(!"finance".equals(mode));
        LinearLayout section = column();
        label(section, "wow".equals(mode) ? "당일 한정 특가 골드박스" : "wrong-day".equals(mode) ? "지난 상품"
            : "daily".equals(mode) ? "하루특가" : "오늘의 상품")
            .setAccessibilityHeading(true);
        if ("split".equals(mode)) {
            card(section, "시험 세제");
            card(section, "4,900원");
        } else if ("package".equals(mode)) {
            card(section, "시험 세제", "1L × 2개", "4,900원");
            card(section, "시험 쿠폰 상품", "1L × 2개", "2,000원");
            card(section, "시험 생수", "1L × 2개", "3,000원", "1,500원");
        } else if ("separate-cards".equals(mode)) {
            card(section, "시험 세제");
            card(section, "1L × 2개", "4,900원");
        } else if ("nested-cards".equals(mode)) {
            LinearLayout row = column();
            row.setClickable(true);
            card(row, "시험 세제");
            card(row, "1L × 2개", "4,900원");
            section.addView(row);
        } else {
            card(section, "시험 세제", "4,900원", "wow".equals(mode) ? "와우할인" : "무료배송");
            card(section, "시험 쿠폰 상품", "2,000원");
            card(section, "시험 생수", "3,000원", "1,500원");
            card(section, "시험 세제", "4,900원");
        }
        page.addView(section);
        card(page, "다른 구역 물건", "800원");
        if ("auth".equals(mode)) label(page, "본인 인증").setAccessibilityHeading(true);
        setContentView(page);
    }
}
