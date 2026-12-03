package dev.pobi.pobi_mobile

import android.content.Context
import android.util.AtomicFile
import java.io.File
import java.io.FileNotFoundException

internal class OwnerCollections(context: Context) {
    enum class Key(val filename: String) { Shopping("shopping"), Contests("contests"), Dining("dining") }
    private val directory = context.noBackupFilesDir

    fun read(key: Key): String? {
        val file = File(directory, key.filename)
        return try {
            String(AtomicFile(file).readFully(), Charsets.UTF_8)
        } catch (error: FileNotFoundException) {
            if (file.exists()) throw error
            null
        }
    }

    fun write(key: Key, text: String) {
        val bytes = text.toByteArray(Charsets.UTF_8)
        require(bytes.size <= 262144)
        val file = AtomicFile(File(directory, key.filename))
        val stream = file.startWrite()
        try {
            stream.write(bytes)
            file.finishWrite(stream)
        } catch (error: Exception) {
            file.failWrite(stream)
            throw error
        }
    }
}
