import org.jetbrains.intellij.platform.gradle.IntelliJPlatformType
import org.jetbrains.intellij.platform.gradle.TestFrameworkType
import org.jetbrains.kotlin.gradle.dsl.JvmDefaultMode

plugins {
    // Not newer than the Kotlin library of the oldest supported IDE (2026.2 brings 2.4.0).
    kotlin("jvm") version "2.4.0"
    kotlin("plugin.serialization") version "2.4.0"
    id("org.jetbrains.intellij.platform") version "2.20.1"
}

group = "io.github.aminmh"
version = providers.gradleProperty("version").get()

repositories {
    mavenCentral()
    intellijPlatform { defaultRepositories() }
}

dependencies {
    intellijPlatform {
        // PhpStorm, because the tests mark lines in PHP, TypeScript and Vue files. The plugin itself may only use what
        // every IDE has; `verifyPlugin` checks that against the other products.
        phpstorm(providers.gradleProperty("platformVersion"))
        bundledPlugins("com.jetbrains.php", "JavaScript", "org.jetbrains.plugins.vue")
        testFramework(TestFrameworkType.Platform)
    }
    testImplementation("junit:junit:4.13.2")
}

kotlin {
    jvmToolchain(25)
    compilerOptions {
        allWarningsAsErrors = true
        // Without this the compiler overrides every default method of the platform's interfaces, old and experimental ones too.
        jvmDefault = JvmDefaultMode.NO_COMPATIBILITY
    }
}

intellijPlatform {
    buildSearchableOptions = false
    pluginConfiguration {
        version = project.version.toString()
        ideaVersion {
            sinceBuild = providers.gradleProperty("pluginSinceBuild")
            untilBuild = provider { null }                  // `verifyPlugin` runs against every new version instead
        }
    }
    pluginVerification {
        ides {
            // One product per run keeps the download small: -PverifyIde=PhpStorm:2026.3.2 (see `just ide-jetbrains-verify`).
            val chosen = providers.gradleProperty("verifyIde").orNull
                ?.split(",")?.map { it.substringBefore(":") to it.substringAfter(":") }
                ?: listOf("PhpStorm", "WebStorm", "IntellijIdea").flatMap { ide -> listOf("2026.2.7", "2026.3.2").map { ide to it } }
            for ((product, ideVersion) in chosen) create(IntelliJPlatformType.valueOf(product), ideVersion)
        }
    }
}

// `./gradlew runIdea` starts an IntelliJ IDEA that needs no license, with its own settings in .intellijPlatform/, not the user's.
intellijPlatformTesting.runIde.register("runIdea") {
    type = IntelliJPlatformType.IntellijIdea
    version = "2026.2.7"
}

tasks.test {
    val cases = layout.projectDirectory.dir("../shared/cases")
    inputs.dir(cases).withPathSensitivity(PathSensitivity.RELATIVE)
    systemProperty("shared.cases", cases.asFile.path)
}

tasks.verifyPlugin {
    // The checker downloads several gigabytes: keep them in the project instead of the home folder.
    systemProperty("plugin.verifier.home.dir", layout.projectDirectory.dir(".intellijPlatform/pluginVerifier").asFile.path)
}
