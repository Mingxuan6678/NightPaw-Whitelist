plugins {
    java
}

group = "cn.nightpaw.npwl"
version = "0.0.2-beta.1"

repositories {
    mavenCentral()
    // Spigot 的 API 不在 Maven 中央仓库，在它自己的快照仓库里
    maven("https://hub.spigotmc.org/nexus/content/repositories/snapshots/")
}

dependencies {
    // 故意编译到 spigot-api 而不是 paper-api：
    // 这样「哪个 API 是 Spigot 没有的」在编译期就会报错，天然保证同一个 jar
    // 在 Paper / Spigot / Purpur 上都能加载（Paper 是 Spigot 的超集）。
    // 只在编译时需要：服务端运行插件时会提供 org.bukkit.* 的所有类。
    compileOnly("org.spigotmc:spigot-api:1.21.2-R0.1-SNAPSHOT")

    testImplementation(platform("org.junit:junit-bom:6.0.0"))
    testImplementation("org.junit.jupiter:junit-jupiter")
    testRuntimeOnly("org.junit.platform:junit-platform-launcher")
}

java {
    // MC 1.21.x 要求 Java 21 运行（Spigot / Paper 都一样）
    toolchain {
        languageVersion.set(JavaLanguageVersion.of(21))
    }
}

tasks.withType<JavaCompile>().configureEach {
    // 源码里有中文提示语，不显式指定 UTF-8 的话 Windows 上 javac 会按 GBK 读，编译出来全是乱码
    options.encoding = "UTF-8"
    options.release.set(21)
}

tasks.jar {
    archiveBaseName.set("NPWLWhitelist")
    manifest {
        attributes(
            "Implementation-Title" to "NPWLWhitelist",
            "Implementation-Version" to project.version,
        )
    }
}

tasks.test {
    useJUnitPlatform()
}
