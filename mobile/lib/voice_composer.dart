import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

class VoiceComposer extends ChangeNotifier {
  VoiceComposer({MethodChannel? channel})
    : _channel = channel ?? const MethodChannel('pobi/speech') {
    _channel.setMethodCallHandler(_handleCallback);
  }

  final MethodChannel _channel;
  bool listening = false;
  bool onDevice = false;
  String? errorMessage;
  ValueChanged<String>? onTranscript;
  VoidCallback? onEmpty;

  Future<void> _handleCallback(MethodCall call) async {
    if (call.method == 'onSpeechResult') {
      final raw = call.arguments;
      if (raw is Map) {
        final text = (raw['text'] ?? '').toString().trim();
        final isFinal = raw['isFinal'] == true;
        if (text.isNotEmpty) {
          onTranscript?.call(text);
        } else if (isFinal) {
          onEmpty?.call();
        }
        if (isFinal) {
          listening = false;
          notifyListeners();
        }
      }
      return;
    }
    if (call.method == 'onSpeechError') {
      listening = false;
      errorMessage = call.arguments?.toString() ?? '음성을 인식하지 못했어요.';
      notifyListeners();
    }
  }

  Future<({bool available, bool onDevice})> checkAvailability() async {
    try {
      final res = await _channel.invokeMapMethod<String, dynamic>('isAvailable');
      onDevice = res?['onDevice'] == true;
      return (available: res?['available'] == true, onDevice: onDevice);
    } on PlatformException {
      return (available: false, onDevice: false);
    } on MissingPluginException {
      return (available: false, onDevice: false);
    }
  }

  Future<bool> toggle({
    required ValueChanged<String> onText,
    VoidCallback? onEmptyResult,
  }) async {
    onTranscript = onText;
    onEmpty = onEmptyResult;
    errorMessage = null;
    if (listening) {
      await stop();
      return false;
    }
    try {
      final res = await _channel.invokeMapMethod<String, dynamic>('startListening');
      onDevice = res?['onDevice'] == true;
      listening = true;
      notifyListeners();
      return true;
    } on PlatformException catch (e) {
      listening = false;
      errorMessage = e.message ?? '이 기기에서 음성 인식을 시작할 수 없어요.';
      notifyListeners();
      return false;
    } on MissingPluginException {
      listening = false;
      errorMessage = '이 환경에서는 음성 인식을 지원하지 않아요.';
      notifyListeners();
      return false;
    }
  }

  Future<void> stop() async {
    if (!listening) return;
    listening = false;
    notifyListeners();
    try {
      await _channel.invokeMethod<void>('stopListening');
    } on PlatformException {
      // Ignore stop errors after listener teardown.
    } on MissingPluginException {
      // Ignore in headless widget tests.
    }
  }

  Future<void> cancel() async {
    listening = false;
    try {
      await _channel.invokeMethod<void>('cancel');
    } on PlatformException {
      // Ignore cancel cleanup failures.
    } on MissingPluginException {
      // Ignore in headless widget tests.
    }
  }

  @override
  void dispose() {
    _channel.setMethodCallHandler(null);
    super.dispose();
  }
}
