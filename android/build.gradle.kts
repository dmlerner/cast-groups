plugins {
    id("com.android.application") version "8.6.1" apply false
    id("org.jetbrains.kotlin.android") version "2.0.20" apply false
    id("org.jetbrains.kotlin.plugin.compose") version "2.0.20" apply false
}

// Nothing generated may land in the Drive folder (Insync syncs it): android/run passes
// -PbuildRoot=~/.local/share/cast-groups/android-build; every module builds under it.
val buildRoot = providers.gradleProperty("buildRoot").orNull
    ?: error("Run Gradle through android/run (it sets -PbuildRoot outside Google Drive).")
allprojects {
    layout.buildDirectory.set(file(buildRoot).resolve("out/" + path.removePrefix(":").ifEmpty { "root" }))
}
