package dev.pobi.pobi_mobile

import android.Manifest
import android.app.KeyguardManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.net.Uri
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.Bundle
import android.os.CancellationSignal
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.util.Base64
import android.view.WindowManager
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

class MainActivity : FlutterActivity() {
    private val vaultAlias = "pobi.private-state.v1"
    private val proofAlias = "pobi.biometric.v1"
    private val keyStore get() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
    private val prefs get() = getSharedPreferences("pobi", MODE_PRIVATE)
    private var prompt: CancellationSignal? = null
    private var homeReply: MethodChannel.Result? = null
    private val mainHandler = Handler(Looper.getMainLooper())
    private val homeTimeout = Runnable { finishHome(false) }
    private val handoffAction = "dev.pobi.pobi_mobile.MAP_HANDOFF"
    private data class HomeMarker(val version: Int, val expires: Long, val proof: String?)
    private val handoffs = mutableMapOf<String, HomeMarker>()
    private fun foregroundUnlocked() =
        hasWindowFocus() && !getSystemService(KeyguardManager::class.java).isDeviceLocked
    private val handoffReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action != handoffAction || intent.`package` != packageName ||
                !isOrderedBroadcast || !foregroundUnlocked()) return
            val id = intent.getStringExtra("task") ?: return
            val version = intent.getIntExtra("version", 0)
            if (!id.matches(Regex("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")) || version < 1) return
            val now = SystemClock.elapsedRealtime()
            val proof = intent.getStringExtra("proof")
            if (proof != null && !proof.matches(Regex("[0-9a-f]{32}"))) return
            handoffs.entries.removeAll { it.value.expires <= now }
            if (handoffs.size >= 32 && !handoffs.containsKey(id)) return
            handoffs[id] = HomeMarker(version, now + if (proof == null) 300_000L else 15_000L, proof)
            resultCode = 1
        }
    }

    override fun onResume() {
        super.onResume()
        val filter = IntentFilter(handoffAction)
        val permission = android.Manifest.permission.DUMP
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(handoffReceiver, filter, permission, null, Context.RECEIVER_EXPORTED)
        } else {
            registerReceiver(handoffReceiver, filter, permission, null)
        }
    }

    override fun onPause() {
        unregisterReceiver(handoffReceiver)
        handoffs.clear()
        super.onPause()
    }

    private fun canHandOff(id: String?, version: Int?): Boolean {
        val marker = handoffs[id] ?: return false
        return foregroundUnlocked() && homeReply == null && marker.version == version &&
            marker.expires > SystemClock.elapsedRealtime()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
    }

    override fun configureFlutterEngine(engine: FlutterEngine) {
        super.configureFlutterEngine(engine)
        val collections = OwnerCollections(applicationContext)
        val messenger = engine.dartExecutor.binaryMessenger
        val queue = messenger.makeBackgroundTaskQueue()
        MethodChannel(messenger, "pobi/shopping", io.flutter.plugin.common.StandardMethodCodec.INSTANCE, queue)
            .setMethodCallHandler { call, reply ->
                try {
                    when (call.method) {
                        "readShoppingInterests" -> reply.success(collections.read(OwnerCollections.Key.Shopping))
                        "writeShoppingInterests" -> {
                            collections.write(OwnerCollections.Key.Shopping, call.arguments as String)
                            reply.success(null)
                        }
                        else -> reply.notImplemented()
                    }
                } catch (_: Exception) {
                    reply.error("shopping_storage", "관심 제품을 저장하거나 읽을 수 없어요.", null)
                }
            }
        MethodChannel(engine.dartExecutor.binaryMessenger, "pobi/private").setMethodCallHandler { call, reply ->
            try {
                when (call.method) {
                    "openFinanceDocuments", "openFinancePortfolio" -> {
                        startActivity(Intent(this, FinanceDocumentsActivity::class.java).putExtra("portfolio", call.method == "openFinancePortfolio"))
                        reply.success(null)
                    }
                    "canReturnToHome" -> reply.success(canHandOff(call.argument("id"), call.argument("version")))
                    "returnToHome" -> {
                        val id = call.argument<String>("id")
                        val proof = call.argument<String>("proof")
                        if (proof == null || handoffs[id]?.proof != proof || !canHandOff(id, call.argument("version"))) {
                            reply.error("home_unavailable", "홈 화면으로 이동할 수 없어요.", null)
                        } else {
                            handoffs.remove(id)
                            val intent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)
                                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                            homeReply = reply
                            mainHandler.postDelayed(homeTimeout, 4000)
                            try {
                                startActivity(intent)
                            } catch (_: RuntimeException) {
                                finishHome(false)
                            }
                        }
                    }
                    "readDiningObservation" -> reply.success(collections.read(OwnerCollections.Key.Dining))
                    "writeDiningObservation" -> {
                        collections.write(OwnerCollections.Key.Dining, call.arguments as String)
                        reply.success(null)
                    }
                    "readContestBookmarks" -> reply.success(collections.read(OwnerCollections.Key.Contests))
                    "writeContestBookmarks" -> {
                        collections.write(OwnerCollections.Key.Contests, call.arguments as String)
                        reply.success(null)
                    }
                    "openSource", "openEventSource", "openContestSource", "openProductSource", "openRepurchaseProduct" -> {
                        val url = call.arguments as String
                        if (call.method == "openEventSource") require(isEventSource(url))
                        else if (call.method == "openContestSource") require(isContestSource(url))
                        else if (call.method == "openRepurchaseProduct") require(
                            Regex("""https://(?:www[.]coupang[.]com/vp/products/[1-9][0-9]{0,19}[?]itemId=[1-9][0-9]{0,19}&vendorItemId=[1-9][0-9]{0,19}|smartstore[.]naver[.]com/[a-z0-9][a-z0-9_-]{0,49}/products/[1-9][0-9]{0,19})""").matches(url)
                        )
                        else if (call.method == "openProductSource") require(
                            Regex("""https://www[.]10x10[.]co[.]kr/shopping/category_prd[.]asp[?]itemid=[1-9][0-9]{0,9}""").matches(url)
                        )
                        else require(url in setOf("https://en.wikipedia.org/wiki/Seoul_Station",
                            "https://en.wikipedia.org/wiki/Busan_station", "https://en.wikipedia.org/wiki/Gwanghwamun",
                            "https://chatgpt.com/settings/usage", "https://claude.ai/new",
                            "https://www.mimefestival.com/library/contestView?no=1249",
                            "https://www.tabling.co.kr/",
                            "https://app.catchtable.co.kr/",
                            "https://www.shillahotels.com/ko/theshilla/seoul/dining/restaurant/palsun.do",
                            "https://www.korail.com/ticket/search/general",
                            "https://www.kobus.co.kr/main.do",
                            "https://txbus.t-money.co.kr/",
                            "https://www.data.go.kr/data/15098552/openapi.do",
                            "https://snxbest.naver.com/product/best/buy?ageType=ALL&categoryId=A&periodType=DAILY&sortType=PRODUCT_BUY",
                            "https://pages.coupang.com/m/149139"))
                        val browser = Intent(Intent.ACTION_VIEW, Uri.parse("https://example.invalid/"))
                            .addCategory(Intent.CATEGORY_BROWSABLE).resolveActivity(packageManager)?.packageName
                        val intent = Intent(Intent.ACTION_VIEW, Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE)
                        if (call.method != "openRepurchaseProduct" && browser != null && browser != "android") intent.setPackage(browser)
                        startActivity(intent)
                        reply.success(null)
                    }
                    "openTablingApp" -> {
                        require(call.arguments == null)
                        val intent = packageManager.getLaunchIntentForPackage("com.mealant.tabling")
                        if (intent == null) {
                            reply.error("tabling_unavailable", "이 기기에서 테이블링 앱을 열 수 없어요.", null)
                        } else {
                            startActivity(intent)
                            reply.success(null)
                        }
                    }
                    "openKorailPlusApp" -> {
                        require(call.arguments == null)
                        val intent = packageManager.getLaunchIntentForPackage("com.korail.talk")
                        if (intent == null) {
                            reply.error("korail_unavailable", "이 기기에서 코레일+ 앱을 열 수 없어요.", null)
                        } else {
                            startActivity(intent)
                            reply.success(null)
                        }
                    }
                    "openTmoneyGoApp" -> {
                        require(call.arguments == null)
                        val intent = packageManager.getLaunchIntentForPackage("kr.co.tmoney.tia")
                        if (intent == null) {
                            reply.error("tmoneygo_unavailable", "이 기기에서 티머니GO 앱을 열 수 없어요.", null)
                        } else {
                            startActivity(intent)
                            reply.success(null)
                        }
                    }
                    "openCatchTableApp" -> {
                        require(call.arguments == null)
                        val intent = packageManager.getLaunchIntentForPackage("co.kr.catchtable.android.catchtable_app")
                        if (intent == null) {
                            reply.error("catchtable_unavailable", "이 기기에서 캐치테이블 앱을 열 수 없어요.", null)
                        } else {
                            startActivity(intent)
                            reply.success(null)
                        }
                    }
                    "openNaverMap" -> {
                        val args = call.arguments as? Map<*, *>
                        val query = (args?.get("query") as? String)?.trim() ?: ""
                        require(query.isNotEmpty() && query.length <= 80)
                        val encoded = Uri.encode(query)
                        val nmapIntent = Intent(
                            Intent.ACTION_VIEW,
                            Uri.parse("nmap://search?query=$encoded&appname=${packageName}"),
                        ).addCategory(Intent.CATEGORY_BROWSABLE)
                        val webIntent = Intent(
                            Intent.ACTION_VIEW,
                            Uri.parse("https://m.map.naver.com/search2/search.naver?query=$encoded"),
                        ).addCategory(Intent.CATEGORY_BROWSABLE)
                        try {
                            if (nmapIntent.resolveActivity(packageManager) != null) {
                                startActivity(nmapIntent)
                            } else {
                                startActivity(webIntent)
                            }
                            reply.success(true)
                        } catch (_: RuntimeException) {
                            reply.success(false)
                        }
                    }
                    "openGroceryCart" -> {
                        val address = when (call.arguments) {
                            "coupang" -> "https://checkout.coupang.com/"
                            "kurly" -> "https://www.kurly.com/cart"
                            "naver" -> "https://shopping.naver.com/cart"
                            else -> throw IllegalArgumentException()
                        }
                        startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(address)).addCategory(Intent.CATEGORY_BROWSABLE))
                        reply.success(null)
                    }
                    "openAdvisor" -> {
                        val url = call.arguments as String
                        require(Regex("https://discord[.]com/channels/@me/[0-9]+").matches(url))
                        startActivity(android.content.Intent(android.content.Intent.ACTION_VIEW, android.net.Uri.parse(url)))
                        reply.success(null)
                    }
                    "canOpenRemoteScreen" -> {
                        val vncIntent = Intent(Intent.ACTION_VIEW, Uri.parse("vnc://127.0.0.1:5900"))
                        reply.success(vncIntent.resolveActivity(packageManager) != null)
                    }
                    "openRemoteScreen" -> {
                        val host = call.arguments as String
                        require(Regex("[A-Za-z0-9.-]{1,120}").matches(host))
                        startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("vnc://$host:5900")))
                        reply.success(null)
                    }
                    "read" -> reply.success(readState())
                    "write" -> { writeState(call.arguments as String); reply.success(null) }
                    "clear" -> {
                        check(prefs.edit().clear().commit())
                        for (alias in listOf(proofAlias, vaultAlias)) keyStore.deleteEntry(alias)
                        reply.success(null)
                    }
                    "publicKey" -> reply.success(approvalPublicKey())
                    "sign" -> sign(call.arguments as String, reply)
                    else -> reply.notImplemented()
                }
            } catch (_: Exception) {
                reply.error("private_store", "기기 보안 기능을 사용할 수 없어요.", null)
            }
        }
        val speechChannel = MethodChannel(messenger, "pobi/speech")
        var recognizer: SpeechRecognizer? = null
        speechChannel.setMethodCallHandler { call, reply ->
            when (call.method) {
                "isAvailable" -> {
                    val onDevice = Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
                        SpeechRecognizer.isOnDeviceRecognitionAvailable(this)
                    val available = SpeechRecognizer.isRecognitionAvailable(this) || onDevice
                    reply.success(mapOf("available" to available, "onDevice" to onDevice))
                }
                "startListening" -> {
                    if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
                        requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 4102)
                        reply.error("permission_denied", "마이크 권한을 허용한 뒤 다시 눌러 주세요.", null)
                        return@setMethodCallHandler
                    }
                    recognizer?.destroy()
                    val rec = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
                        SpeechRecognizer.isOnDeviceRecognitionAvailable(this)
                    ) SpeechRecognizer.createOnDeviceSpeechRecognizer(this)
                    else SpeechRecognizer.createSpeechRecognizer(this)
                    recognizer = rec
                    rec.setRecognitionListener(object : RecognitionListener {
                        override fun onReadyForSpeech(params: Bundle?) {}
                        override fun onBeginningOfSpeech() {}
                        override fun onRmsChanged(rmsdB: Float) {}
                        override fun onBufferReceived(buffer: ByteArray?) {}
                        override fun onEndOfSpeech() {}
                        override fun onError(error: Int) {
                            speechChannel.invokeMethod("onSpeechError", "음성을 인식하지 못했어요.")
                        }
                        override fun onResults(results: Bundle?) {
                            val text = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull() ?: ""
                            speechChannel.invokeMethod("onSpeechResult", mapOf("text" to text, "isFinal" to true))
                        }
                        override fun onPartialResults(partialResults: Bundle?) {
                            val text = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull() ?: ""
                            if (text.isNotEmpty()) {
                                speechChannel.invokeMethod("onSpeechResult", mapOf("text" to text, "isFinal" to false))
                            }
                        }
                        override fun onEvent(eventType: Int, params: Bundle?) {}
                    })
                    val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                        putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                        putExtra(RecognizerIntent.EXTRA_LANGUAGE, "ko-KR")
                        putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                        putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
                    }
                    rec.startListening(intent)
                    reply.success(mapOf("onDevice" to (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && SpeechRecognizer.isOnDeviceRecognitionAvailable(this))))
                }
                "stopListening" -> {
                    recognizer?.stopListening()
                    reply.success(null)
                }
                "cancel" -> {
                    recognizer?.cancel()
                    recognizer?.destroy()
                    recognizer = null
                    reply.success(null)
                }
                else -> reply.notImplemented()
            }
        }
    }

    private fun finishHome(stopped: Boolean) {
        val reply = homeReply ?: return
        homeReply = null
        mainHandler.removeCallbacks(homeTimeout)
        if (stopped) reply.success(null)
        else reply.error("home_unavailable", "홈 화면을 확인할 수 없어요.", null)
    }

    override fun onStop() {
        super.onStop()
        finishHome(!isChangingConfigurations)
    }

    override fun onDestroy() {
        finishHome(false)
        prompt?.cancel()
        super.onDestroy()
    }

    private fun isEventSource(raw: String): Boolean {
        val uri = java.net.URI(raw)
        return uri.scheme == "https" && uri.rawAuthority in setOf(
            "health.kdca.go.kr", "www.goodprice.go.kr", "yeyak.seoul.go.kr"
        ) && uri.rawPath.startsWith("/")
    }

    private fun isContestSource(url: String): Boolean =
        url == "https://dacon.io/competitions/" || url == "https://www.drivendata.org/competitions/" ||
            Regex("""https://(?:www\.drivendata\.org|platform\.k12-ai-infrastructure\.org)/competitions/[0-9]+/[a-z0-9-]+/""").matches(url)

    private fun pack(data: ByteArray) = Base64.encodeToString(data, Base64.NO_WRAP)
    private fun unpack(data: String) = Base64.decode(data, Base64.DEFAULT)
    private fun vaultKey(): SecretKey {
        val existing = keyStore.getKey(vaultAlias, null) as? SecretKey
        if (existing != null) return existing
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(KeyGenParameterSpec.Builder(vaultAlias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
        return generator.generateKey()
    }

    private fun writeState(state: String) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, vaultKey())
        val ciphertext = cipher.doFinal(state.toByteArray(Charsets.UTF_8))
        check(prefs.edit().putString("vault", pack(cipher.iv) + "." + pack(ciphertext)).commit())
    }

    private fun readState(): String? {
        val parts = prefs.getString("vault", null)?.split(".") ?: return null
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, vaultKey(), GCMParameterSpec(128, unpack(parts[0])))
        return String(cipher.doFinal(unpack(parts[1])), Charsets.UTF_8)
    }

    private fun approvalPublicKey(): String? {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return null
        val manager = getSystemService(BiometricManager::class.java)
        if (manager.canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG) != BiometricManager.BIOMETRIC_SUCCESS) return null
        val existing = keyStore.getCertificate(proofAlias)
        if (existing != null) {
            Signature.getInstance("SHA256withECDSA").initSign(keyStore.getKey(proofAlias, null) as PrivateKey)
            return pack(existing.publicKey.encoded)
        }
        val generator = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore")
        generator.initialize(KeyGenParameterSpec.Builder(proofAlias, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
            .setUserAuthenticationRequired(true)
            .setInvalidatedByBiometricEnrollment(true)
            .setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG)
            .build())
        return pack(generator.generateKeyPair().public.encoded)
    }

    private fun sign(challenge: String, reply: MethodChannel.Result) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R || prompt != null) {
            reply.error("biometrics", "이 기기에서 승인할 수 없어요.", null)
            return
        }
        val signature = Signature.getInstance("SHA256withECDSA")
        signature.initSign(keyStore.getKey(proofAlias, null) as PrivateKey)
        val signal = CancellationSignal()
        prompt = signal
        val biometric = BiometricPrompt.Builder(this)
            .setTitle("포비 모의 주문 승인")
            .setSubtitle("1,000원 · 모의 주문 1건")
            .setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG)
            .setNegativeButton("돌아가기", mainExecutor) { _, _ ->
                if (prompt === signal) {
                    prompt = null
                    reply.error("cancelled", "본인 확인을 취소했어요.", null)
                }
            }.build()
        biometric.authenticate(BiometricPrompt.CryptoObject(signature), signal, mainExecutor,
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationError(code: Int, message: CharSequence) {
                    if (prompt !== signal) return
                    prompt = null
                    reply.error("biometrics", "본인 확인을 마치지 못했어요.", null)
                }
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    if (prompt !== signal) return
                    prompt = null
                    try {
                        val signer = checkNotNull(result.cryptoObject?.signature)
                        signer.update(challenge.toByteArray(Charsets.UTF_8))
                        reply.success(pack(signer.sign()))
                    } catch (_: Exception) {
                        reply.error("biometrics", "승인 서명을 만들 수 없어요.", null)
                    }
                }
            })
    }
}
