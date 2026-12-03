package dev.pobi.pobi_mobile

import android.annotation.SuppressLint
import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.view.WindowManager
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.LinearLayout
import io.flutter.FlutterInjector
import org.json.JSONObject

class FinanceDocumentsActivity : Activity() {
    private lateinit var reader: WebView
    private var waiting: ValueCallback<Array<Uri>>? = null

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        val portfolio = intent.getBooleanExtra("portfolio", false)
        val loader = FlutterInjector.instance().flutterLoader()
        fun asset(name: String) = assets.open(loader.getLookupKeyForAsset("assets/finance/" + name)).bufferedReader().use { it.readText() }
        val html = asset(if (portfolio) "portfolio.html" else "index.html")
        val sources = JSONObject(asset("sources.json"))
        reader = WebView(this)
        reader.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = !portfolio
            allowFileAccess = false
            allowContentAccess = false
            blockNetworkLoads = true
            cacheMode = android.webkit.WebSettings.LOAD_NO_CACHE
        }
        reader.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val uri = request.url
                if (!portfolio || !request.isForMainFrame || !request.hasGesture() || uri.scheme != "https" ||
                    uri.authority != "sources.pobi.invalid" || uri.query != null || uri.fragment != null) return true
                val id = uri.encodedPath?.removePrefix("/") ?: return true
                if (id == "pdf") startActivityForResult(Intent(this@FinanceDocumentsActivity, FinanceDocumentsActivity::class.java), PDF_READER)
                else sources.optJSONObject(id)?.let { source ->
                    val ack = openFinanceSource(id, source)
                    reader.evaluateJavascript("window.pobiSourceOpened?.(" + JSONObject.quote(id) + "," + JSONObject.quote(ack) + ")", null)
                }
                return true
            }
        }
        reader.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
                waiting?.onReceiveValue(null)
                waiting = callback
                try {
                    startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                        addCategory(Intent.CATEGORY_OPENABLE)
                        type = if (portfolio) "text/*" else "application/pdf"
                    }, 1)
                } catch (_: android.content.ActivityNotFoundException) {
                    finishPick(null)
                }
                return true
            }
        }
        setContentView(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            fitsSystemWindows = true
            setBackgroundColor(Color.WHITE)
            addView(reader, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
            addView(Button(this@FinanceDocumentsActivity).apply {
                text = "포비 대화로 돌아가기"
                setTextColor(Color.rgb(53, 68, 155))
                setOnClickListener { returnToChat() }
            }, LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
        })
        reader.loadDataWithBaseURL("https://documents.pobi.invalid/", html, "text/html", "UTF-8", null)
    }
    private fun returnToChat() {
        setResult(RESULT_OK)
        finish()
    }

    private companion object {
        const val PDF_READER = 2
    }

    private fun openFinanceSource(id: String, source: JSONObject): String {
        val pkg = source.optString("android")
        if (pkg.isNotEmpty()) {
            val launch = packageManager.getLaunchIntentForPackage(pkg)
            if (launch != null) try { startActivity(launch); return "app" } catch (_: RuntimeException) { /* Try official web. */ }
            if (id == "toss") return "missing"
        }
        return try {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(source.getString("web"))).addCategory(Intent.CATEGORY_BROWSABLE))
            "web"
        } catch (_: RuntimeException) { "failed" }
    }
    private fun finishPick(uri: Uri?) {
        waiting?.onReceiveValue(uri?.let { arrayOf(it) })
        waiting = null
    }
    @Deprecated("System file picker result")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == PDF_READER && resultCode == RESULT_OK) returnToChat()
        if (requestCode == 1) finishPick(data?.data?.takeIf { resultCode == RESULT_OK && it.scheme == "content" })
    }
    override fun onStop() {
        super.onStop()
        if (waiting == null) reader.evaluateJavascript("window.pobiForgetFiles?.();window.pobiPortfolioBackground?.()", null)
    }
    override fun onResume() {
        super.onResume()
        if (::reader.isInitialized) reader.evaluateJavascript("window.pobiPortfolioForeground?.()", null)
    }
    override fun onDestroy() {
        finishPick(null)
        (reader.parent as? android.view.ViewGroup)?.removeView(reader)
        reader.destroy()
        super.onDestroy()
    }
}
