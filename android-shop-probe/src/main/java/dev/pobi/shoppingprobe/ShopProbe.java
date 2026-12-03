package dev.pobi.shoppingprobe;

import android.app.Activity;
import android.app.Instrumentation;
import android.app.UiAutomation;
import android.graphics.Rect;
import android.os.Bundle;
import android.util.Base64;
import android.view.accessibility.AccessibilityNodeInfo;
import org.json.JSONArray;
import org.json.JSONObject;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** One read on an explicitly requested phone. No background service, storage or network. */
public final class ShopProbe extends Instrumentation {
    private static final String COUPANG = "com.coupang.mobile";
    private static final String TOSS = "viva.republica.toss";
    private static final Pattern PRICE = Pattern.compile(
        "^(?:판매가\\s*)?([1-9]\\d{0,2}(?:,\\d{3})+|[1-9]\\d{0,8})\\s*원$");
    private static final Pattern RESTRICTED = Pattern.compile(
        "와우|회원|쿠폰|카드|적립|최대혜택|최저가|부터|품절|로그인|본인인증|비밀번호|계좌|잔액|송금|결제|배송지|주문내역|연락처|전화번호|광고|@|://|[0-9][0-9 -]{8,}[0-9]");
    private static final Pattern TITLE = Pattern.compile("[가-힣a-zA-Z0-9][가-힣ㄱ-ㅎㅏ-ㅣa-zA-Z0-9 .,()&%+×/·'’_-]{1,78}");
    // A standalone label must identify both unit size and a positive pack count.
    private static final String COUNT_UNIT = "(?:개입|개|입|병|팩|캔|봉)";
    private static final Pattern PACK = Pattern.compile(
        "(?=[0-9.]*[1-9])[0-9]{1,6}(?:\\.[0-9]{1,3})?\\s*(?:ml|l|kg|g|밀리리터|리터|킬로그램|그램)"
        + "(?:\\s*[×x]\\s*[1-9][0-9]{0,3}(?:\\s*" + COUNT_UNIT + ")?"
        + "|(?:\\s*,\\s*|\\s+)[1-9][0-9]{0,3}\\s*" + COUNT_UNIT + ")", Pattern.CASE_INSENSITIVE);
    private String shop;
    private boolean enterShopping;
    private String searchStep;
    private String query64;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        shop = args == null ? "" : args.getString("shop", "");
        enterShopping = args != null && "1".equals(args.getString("enter_shop"));
        searchStep = args == null ? null : args.getString("search_step");
        query64 = args == null ? null : args.getString("query64");
        start();
    }

    @Override public void onStart() {
        Bundle result = new Bundle();
        try {
            String pkg = "coupang".equals(shop) ? COUPANG : "toss".equals(shop) ? TOSS : null;
            if (pkg != null) {
                UiAutomation ui = getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES);
                if (searchStep != null || query64 != null) {
                    if (searchStep != null && query64 != null && query64.matches("[A-Za-z0-9_-]{1,256}")) {
                        byte[] bytes = Base64.decode(query64, Base64.URL_SAFE);
                        String query = new String(bytes, StandardCharsets.UTF_8);
                        if (query64.equals(Base64.encodeToString(bytes, Base64.URL_SAFE | Base64.NO_WRAP | Base64.NO_PADDING)))
                            searchStep(ui, pkg, shop, query, searchStep, result);
                    }
                } else {
                    JSONObject rows = readStable(ui, pkg, shop);
                    if (rows != null) putResult(result, rows);
                    else if ("toss".equals(shop) && pendingTab(ui.getRootInActiveWindow(), pkg) != null) {
                        if (enterShopping) enterShoppingTab(ui, pkg);
                        result.putString("pobi_shop_status", "waiting_tab");
                    }
                }
            }
        } catch (Exception ignored) {
            // No node text or platform error leaves the device on a failed read.
        }
        finish(Activity.RESULT_OK, result);
    }

    private static void putResult(Bundle result, JSONObject rows) {
        byte[] bytes = rows.toString().getBytes(StandardCharsets.UTF_8);
        result.putString("pobi_shop", Base64.encodeToString(bytes, Base64.URL_SAFE | Base64.NO_WRAP | Base64.NO_PADDING));
    }

    private static final String[] SEARCH_LABELS = {
        "상품 검색", "상품검색", "쇼핑 검색", "쿠팡에서 검색", "쿠팡 검색", "토스쇼핑 검색", "토스쇼핑에서 검색"
    };

    private static boolean searchLabel(CharSequence label) {
        for (String name : SEARCH_LABELS) if (name.equals(clean(label))) return true;
        return false;
    }

    private static boolean protectedSearch(AccessibilityNodeInfo root, String pkg) {
        if (authOrOrder(root, pkg)) return true;
        for (String label : new String[]{"본인인증", "본인 인증", "비밀번호", "비밀번호 입력", "로그인",
                "인증번호 입력", "결제", "결제하기", "주문하기", "주문/결제", "결제수단", "배송지",
                "계좌", "잔액", "송금", "송금하기", "대출", "계좌번호 입력"}) {
            if (!exact(root, pkg, label).isEmpty()) return true;
        }
        return false;
    }

    private static boolean shoppingContext(AccessibilityNodeInfo root, String pkg, String shop) {
        if (!"toss".equals(shop) || selectedShop(root, pkg)) return true;
        for (String title : new String[]{"토스쇼핑 검색", "토스쇼핑 검색 결과"}) {
            for (AccessibilityNodeInfo heading : exact(root, pkg, title))
                if (heading.isHeading() && !heading.isClickable()) return true;
        }
        return false;
    }

    private static boolean inspectFields(AccessibilityNodeInfo node, String pkg,
            List<AccessibilityNodeInfo> matches, int depth, int[] visited) {
        if (node == null || !node.isVisibleToUser()) return true;
        if (!owned(node, pkg) || depth > 24 || ++visited[0] > 750 || node.isPassword()) return false;
        if (node.isEditable()) {
            int variation = node.getInputType() & android.text.InputType.TYPE_MASK_VARIATION;
            if (variation == android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD
                    || variation == android.text.InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
                    || variation == android.text.InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD
                    || (node.getInputType() & android.text.InputType.TYPE_MASK_CLASS) == android.text.InputType.TYPE_CLASS_NUMBER)
                return false;
            // Reject forms that also ask for an address, contact, or any other input.
            if (!node.isEnabled() || !(searchLabel(node.getHintText()) || searchLabel(node.getContentDescription())))
                return false;
            matches.add(node);
        }
        for (int i = 0; i < node.getChildCount(); i++)
            if (!inspectFields(node.getChild(i), pkg, matches, depth + 1, visited)) return false;
        return true;
    }

    private static Set<AccessibilityNodeInfo> buttons(AccessibilityNodeInfo scope, String pkg, String[] labels) {
        Set<AccessibilityNodeInfo> found = new HashSet<>();
        for (String label : labels) {
            for (AccessibilityNodeInfo node : exact(scope, pkg, label)) {
                if (node.isEditable()) continue;
                AccessibilityNodeInfo target = node.isClickable() ? node : node.getParent();
                if (!owned(target, pkg) || !target.isEnabled() || !target.isClickable() || target.isEditable()
                        || target.isPassword() || target.equals(scope)) continue;
                found.add(target);
            }
        }
        return found;
    }

    private static class SearchAction {
        final AccessibilityNodeInfo node;
        final int action;
        final String status;

        SearchAction(AccessibilityNodeInfo node, int action, String status) {
            this.node = node;
            this.action = action;
            this.status = status;
        }
    }

    private static SearchAction searchAction(AccessibilityNodeInfo root, String pkg, String shop, String query, String step) {
        if (!owned(root, pkg) || protectedSearch(root, pkg) || !shoppingContext(root, pkg, shop)) return null;
        List<AccessibilityNodeInfo> fields = new ArrayList<>();
        if (!inspectFields(root, pkg, fields, 0, new int[]{0}) || fields.size() > 1) return null;
        AccessibilityNodeInfo field = fields.isEmpty() ? null : fields.get(0);
        if (step.equals("open") || step.equals("open_after_tab")) {
            if (field != null) return new SearchAction(field, 0, "search_form");
            Set<AccessibilityNodeInfo> open = buttons(root, pkg, SEARCH_LABELS);
            return open.size() == 1 ? new SearchAction(open.iterator().next(),
                AccessibilityNodeInfo.ACTION_CLICK, "search_opened") : null;
        }
        if (field == null) return null;
        if (step.equals("type") && field.getActionList().contains(AccessibilityNodeInfo.AccessibilityAction.ACTION_SET_TEXT))
            return new SearchAction(field, AccessibilityNodeInfo.ACTION_SET_TEXT, "search_typed");
        // The host invokes verify in fresh instrumentation after SET_TEXT. Its
        // boolean action reply alone says nothing about the field's stored text.
        if (field.isShowingHintText() || field.getText() == null || !query.contentEquals(field.getText())) return null;
        if (step.equals("verify")) return new SearchAction(field, 0, "search_verified");
        if (step.equals("submit")) {
            AccessibilityNodeInfo form = field.getParent();
            if (!owned(form, pkg) || form.equals(root)) return null;
            Set<AccessibilityNodeInfo> submit = buttons(form, pkg, new String[]{"검색", "검색하기", "상품 검색 실행"});
            if (submit.size() == 1)
                return new SearchAction(submit.iterator().next(), AccessibilityNodeInfo.ACTION_CLICK, "search_submitted");
            if (submit.isEmpty() && android.os.Build.VERSION.SDK_INT >= 30 && field.getActionList().contains(
                    AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER))
                return new SearchAction(field, AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.getId(), "search_submitted");
        }
        return null;
    }

    static void searchStep(UiAutomation ui, String pkg, String shop, String query, String step, Bundle result) throws Exception {
        if (query == null || query.length() < 2 || query.length() > 64 || !query.equals(query.trim())
                || !query.matches("[가-힣a-zA-Z0-9 +./()×-]+")) return;
        AccessibilityNodeInfo root = ui.getRootInActiveWindow();
        if (!owned(root, pkg)) return;
        if (protectedSearch(root, pkg)) {
            result.putString("pobi_shop_status", "search_private");
            return;
        }
        if (step.equals("read")) {
            JSONObject first = searchResults(root, pkg, shop, query);
            AccessibilityNodeInfo current = ui.getRootInActiveWindow();
            if (!owned(current, pkg) || root.getWindowId() != current.getWindowId()) return;
            JSONObject second = searchResults(current, pkg, shop, query);
            if (first != null && first.toString().equals(String.valueOf(second))) putResult(result, second);
            else result.putString("pobi_shop_status", "search_loading");
            return;
        }
        if (step.equals("open") && shop.equals("toss") && !shoppingContext(root, pkg, shop)) {
            if (inspectFields(root, pkg, new ArrayList<>(), 0, new int[]{0}) && enterShoppingTab(ui, pkg))
                result.putString("pobi_shop_status", "search_tab_opened");
            return;
        }
        SearchAction first = searchAction(root, pkg, shop, query, step);
        if (first == null) {
            result.putString("pobi_shop_status", "search_loading");
            return;
        }
        SearchAction current = searchAction(ui.getRootInActiveWindow(), pkg, shop, query, step);
        if (current == null || !first.node.equals(current.node) || first.node.getWindowId() != current.node.getWindowId()
                || first.action != current.action) return;
        Bundle arguments = null;
        if (current.action == AccessibilityNodeInfo.ACTION_SET_TEXT) {
            arguments = new Bundle();
            arguments.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, query);
        }
        if (current.action == 0 || current.node.performAction(current.action, arguments))
            result.putString("pobi_shop_status", current.status);
    }

    private static JSONObject searchResults(AccessibilityNodeInfo root, String pkg, String shop, String query) throws Exception {
        List<AccessibilityNodeInfo> fields = new ArrayList<>();
        if (protectedSearch(root, pkg) || !shoppingContext(root, pkg, shop)
                || !inspectFields(root, pkg, fields, 0, new int[]{0}) || fields.size() > 1) return null;
        if (!fields.isEmpty() && (!query.equals(clean(fields.get(0).getText())) || fields.get(0).isShowingHintText()))
            return null;
        JSONObject found = null;
        for (String label : new String[]{query + " 검색 결과", query + " 검색결과", "검색 결과: " + query,
                "'" + query + "' 검색 결과", "“" + query + "” 검색 결과", "‘" + query + "’ 검색 결과"}) {
            for (AccessibilityNodeInfo heading : exact(root, pkg, label)) {
                AccessibilityNodeInfo section = heading.getParent();
                if (!owned(section, pkg) || section.equals(root) || heading.isEditable() || heading.isClickable()
                        || section.isClickable() || !heading.equals(section.getChild(0))
                        || section.getChildCount() < 2 || section.getChildCount() > 24) continue;
                JSONArray items = cards(section, pkg, false, false);
                boolean wow = false;
                if (items.length() == 0 && shop.equals("coupang")) {
                    items = cards(section, pkg, true, true);
                    wow = true;
                }
                if (items.length() == 0) continue;
                if (found != null) return null;
                found = new JSONObject().put("shop", shop).put("product_query", query).put("items", items);
                if (wow) found.put("price_condition", "wow");
            }
        }
        return found;
    }

    static JSONObject readStable(UiAutomation ui, String pkg, String shop) throws Exception {
        AccessibilityNodeInfo root = ui.getRootInActiveWindow();
        if (!owned(root, pkg)) return null;
        JSONObject first = read(root, pkg, shop);
        if (first == null) return null;
        AccessibilityNodeInfo current = ui.getRootInActiveWindow();
        if (!owned(current, pkg) || current.getWindowId() != root.getWindowId()) return null;
        JSONObject second = read(current, pkg, shop);
        return first.toString().equals(String.valueOf(second)) ? second : null;
    }

    private static boolean owned(AccessibilityNodeInfo node, String pkg) {
        return node != null && node.isVisibleToUser() && pkg.contentEquals(
            node.getPackageName() == null ? "" : node.getPackageName());
    }

    private static String clean(CharSequence value) {
        return value == null ? "" : value.toString().trim();
    }

    private static List<AccessibilityNodeInfo> exact(AccessibilityNodeInfo root, String pkg, String label) {
        List<AccessibilityNodeInfo> matches = new ArrayList<>();
        for (AccessibilityNodeInfo hit : root.findAccessibilityNodeInfosByText(label)) {
            if (owned(hit, pkg) && (label.equals(clean(hit.getText()))
                    || label.equals(clean(hit.getContentDescription())))) matches.add(hit);
        }
        return matches;
    }

    private static boolean selectedShop(AccessibilityNodeInfo root, String pkg) {
        for (String label : new String[]{"토스쇼핑", "쇼핑"}) {
            for (AccessibilityNodeInfo hit : exact(root, pkg, label)) {
                AccessibilityNodeInfo parent = hit.getParent();
                if (hit.isSelected() || (owned(parent, pkg) && parent.isSelected())) return true;
            }
        }
        return false;
    }

    private static boolean authOrOrder(AccessibilityNodeInfo root, String pkg) {
        for (String prompt : new String[]{"본인인증", "본인 인증", "비밀번호 입력", "로그인", "결제하기", "주문하기"}) {
            for (AccessibilityNodeInfo control : exact(root, pkg, prompt)) {
                if (control.isClickable() || control.isHeading() || control.isFocused()) return true;
            }
        }
        return false;
    }

    private static AccessibilityNodeInfo pendingTab(AccessibilityNodeInfo root, String pkg) {
        if (!owned(root, pkg) || authOrOrder(root, pkg) || selectedShop(root, pkg)) return null;
        Rect window = new Rect();
        root.getBoundsInScreen(window);
        AccessibilityNodeInfo hit = null;
        for (String label : new String[]{"토스쇼핑", "쇼핑"}) {
            for (AccessibilityNodeInfo node : exact(root, pkg, label)) {
                AccessibilityNodeInfo parent = node.getParent();
                AccessibilityNodeInfo button = node.isClickable() ? node : parent;
                if (!owned(button, pkg) || !button.isClickable() || !button.isEnabled()) continue;
                Rect bounds = new Rect();
                button.getBoundsInScreen(bounds);
                if (bounds.isEmpty() || !window.contains(bounds) || bounds.top < window.bottom - window.height() / 4
                        || bounds.width() > window.width() * 2 / 5 || bounds.height() > window.height() / 5) continue;
                if (hit != null && !hit.equals(button)) return null;
                hit = button;
            }
        }
        return hit;
    }

    static boolean enterShoppingTab(UiAutomation ui, String pkg) {
        AccessibilityNodeInfo first = pendingTab(ui.getRootInActiveWindow(), pkg);
        if (first == null) return false;
        AccessibilityNodeInfo current = pendingTab(ui.getRootInActiveWindow(), pkg);
        if (!first.equals(current) || first.getWindowId() != current.getWindowId()) return false;
        String role = clean(current.getExtras().getCharSequence("AccessibilityNodeInfo.roleDescription"));
        if (!"android.app.ActionBar$Tab".contentEquals(clean(current.getClassName()))
                && !role.equalsIgnoreCase("tab") && !role.equals("탭")) return false;
        return current.performAction(AccessibilityNodeInfo.ACTION_CLICK);
    }

    private static JSONObject read(AccessibilityNodeInfo root, String pkg, String shop) throws Exception {
        if (("toss".equals(shop) && !selectedShop(root, pkg)) || authOrOrder(root, pkg)) return null;
        String[] titles = "toss".equals(shop) ? new String[]{"하루특가", "하루 특가", "오늘의 상품", "오늘의 특가", "오늘의상품"}
            : new String[]{"골드박스", "당일 한정 특가 골드박스", "오늘의 특가", "오늘의 상품", "오늘의특가"};
        JSONObject found = null;
        for (String title : titles) {
            for (AccessibilityNodeInfo heading : exact(root, pkg, title)) {
                AccessibilityNodeInfo section = heading.getParent();
                // A global content root, a navigation button or an incidental text match
                // cannot establish which daily section owns the following cards.
                if (!owned(section, pkg) || section.equals(root) || heading.isClickable()
                        || heading.isSelected() || section.isClickable() || section.isScrollable()
                        || section.getChildCount() < 2 || section.getChildCount() > 24
                        || !heading.equals(section.getChild(0))) continue;
                boolean wow = "coupang".equals(shop) && title.endsWith("골드박스");
                JSONArray items = cards(section, pkg, wow, false);
                if (items.length() == 0) continue;
                if (found != null) return null;
                found = new JSONObject().put("shop", shop).put("items", items);
                if (wow) found.put("price_condition", "wow");
            }
        }
        return found;
    }

    private static JSONArray cards(AccessibilityNodeInfo section, String pkg, boolean wow, boolean requireWowMarker) throws Exception {
        AccessibilityNodeInfo list = section;
        int first = 1;
        if (section.getChildCount() == 2) {
            AccessibilityNodeInfo candidate = section.getChild(1);
            if (owned(candidate, pkg) && !candidate.isClickable()
                    && (candidate.isScrollable() || candidate.getCollectionInfo() != null)) {
                list = candidate;
                first = 0;
            }
        }
        JSONArray result = new JSONArray();
        Set<String> seen = new HashSet<>();
        for (int i = first; i < Math.min(list.getChildCount(), first + 24) && result.length() < 3; i++) {
            AccessibilityNodeInfo row = list.getChild(i);
            if (!owned(row, pkg)) continue;
            if (row.isHeading() || (!row.isClickable() && row.getCollectionItemInfo() == null)) break;
            List<String> labels = new ArrayList<>();
            if (!labels(row, pkg, labels, 0, new int[]{0}, wow)) continue;
            if (requireWowMarker && exact(row, pkg, "와우할인").isEmpty()) continue;
            JSONObject product = product(labels);
            if (product != null && seen.add(product.toString())) result.put(product);
        }
        return result;
    }

    private static boolean labels(AccessibilityNodeInfo node, String pkg, List<String> out, int depth, int[] count, boolean wow) {
        if (node == null || !node.isVisibleToUser()) return true;
        if (!owned(node, pkg) || depth > 6 || ++count[0] > 32 || node.getChildCount() > 16
                || node.isPassword() || node.isEditable() || node.isHeading()
                || (depth > 0 && (node.isClickable() || node.getCollectionItemInfo() != null))) return false;
        for (String raw : new String[]{clean(node.getText()), clean(node.getContentDescription())}) {
            if (raw.length() > 200) return false;
            for (String line : raw.split("\\r?\\n")) {
                String value = line.trim();
                if (wow && value.equals("와우할인")) continue;
                if (RESTRICTED.matcher(value).find()) return false;
                if (!value.isEmpty() && !out.contains(value)) out.add(value);
            }
        }
        for (int i = 0; i < node.getChildCount(); i++)
            if (!labels(node.getChild(i), pkg, out, depth + 1, count, wow)) return false;
        return true;
    }

    static JSONObject product(List<String> labels) throws Exception {
        String name = null;
        String pack = null;
        Integer price = null;
        for (String label : labels) {
            Matcher match = PRICE.matcher(label);
            if (match.matches()) {
                if (price != null) return null;
                price = Integer.valueOf(match.group(1).replace(",", ""));
            } else if (PACK.matcher(label).matches()) {
                if (pack != null) return null;
                pack = label;
            } else if (label.equals("무료배송") || label.equals("로켓배송") || label.matches("[0-9]{1,2}%")) {
                continue;
            } else if (name == null && TITLE.matcher(label).matches() && !label.matches(".*[0-9]\\s*원.*")
                    && !label.matches("[0-9.,% ]+")) {
                name = label;
            } else return null;
        }
        if (name == null || price == null || price <= 0 || price > 99999999) return null;
        if (pack != null) {
            // A numbered title may already describe another size or bundle.
            if (name.matches(".*[0-9].*")) return null;
            name = name + " " + pack;
            if (!TITLE.matcher(name).matches()) return null;
        }
        return new JSONObject().put("name", name).put("price", price);
    }
}
