plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

android {
    namespace = "com.castgroups"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.castgroups"
        minSdk = 30
        targetSdk = 35
        versionCode = 1
        versionName = "0.1"
    }

    buildTypes {
        release {
            // Signed with the debug keystore via android.injected.signing.* in gradle.properties.
            isMinifyEnabled = false
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    buildFeatures { compose = true }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.activity:activity-compose:1.9.1")
    implementation("androidx.compose.ui:ui:1.6.8")
    implementation("androidx.compose.material3:material3:1.2.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.1")
    implementation("androidx.compose.material:material-icons-core:1.6.8")
    implementation("androidx.glance:glance-appwidget:1.1.0")
    implementation("androidx.glance:glance-material3:1.1.0")
    implementation("androidx.work:work-runtime-ktx:2.9.1")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-core:1.8.1")
}

// JVM tests talk to tools/mock_server.py: android/run test starts it and exports MOCK_URL / MOCK_OFFLINE_ID.
tasks.withType<Test>().configureEach {
    val url = System.getenv("MOCK_URL") ?: ""
    val off = System.getenv("MOCK_OFFLINE_ID") ?: ""
    systemProperty("mock.url", url)
    systemProperty("mock.offline", off)
    inputs.property("mockUrl", url)
    outputs.upToDateWhen { false }
    outputs.cacheIf { false }
}
