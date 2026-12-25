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
    // The key is never in this repository. Without one the zip is unsigned, and the IDE warns before it installs it.
    signing {
        certificateChainFile = layout.file(providers.environmentVariable("PLUGIN_CERTIFICATE_FILE").map(::File))
        privateKeyFile = layout.file(providers.environmentVariable("PLUGIN_KEY_FILE").map(::File))
        password = providers.environmentVariable("PLUGIN_KEY_PASSWORD")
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

// No zip leaves this project with a failing shared case.
tasks.buildPlugin { dependsOn(tasks.test) }

tasks.verifyPlugin {
    // The checker downloads several gigabytes: keep them in the project instead of the home folder.
    systemProperty("plugin.verifier.home.dir", layout.projectDirectory.dir(".intellijPlatform/pluginVerifier").asFile.path)
}

// The files that an update site serves, in build/update-site/: the zip, signed when there is a key, and the list that IDEs read.
tasks.register<Sync>("updateSite") {
    val signed = providers.environmentVariable("PLUGIN_KEY_FILE").isPresent
    val name = "developer-assistant-jetbrains-${project.version}.zip"
    val values = mapOf("file" to name, "version" to project.version.toString(), "since" to providers.gradleProperty("pluginSinceBuild").get())
    inputs.properties(values)
    from(if (signed) tasks.signPlugin.flatMap { it.signedArchiveFile } else tasks.buildPlugin.flatMap { it.archiveFile }) { rename { name } }
    from("updatePlugins.xml") { expand(values) }
    into(layout.buildDirectory.dir("update-site"))
    // Signing is skipped, not failed, when one of its files is missing. Never publish a list without its zip.
    val zip = layout.buildDirectory.file("update-site/$name")
    doLast { check(zip.get().asFile.isFile) { "The plugin was not signed. Check PLUGIN_CERTIFICATE_FILE, PLUGIN_KEY_FILE and PLUGIN_KEY_PASSWORD." } }
}
