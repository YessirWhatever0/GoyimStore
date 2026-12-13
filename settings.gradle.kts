pluginManagement {
    repositories {
        google {
            content {
                includeGroupByRegex("com\\.android(\\..*)?")
                includeGroupByRegex("com\\.google\\.android(\\..*)?")
                includeGroupByRegex("androidx(\\..*)?")
                includeGroup("com.google.testing.platform")
            }
        }
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google {
            content {
                includeGroupByRegex("com\\.android(\\..*)?")
                includeGroupByRegex("com\\.google\\.android(\\..*)?")
                includeGroupByRegex("androidx(\\..*)?")
                includeGroup("com.google.testing.platform")
            }
        }
        mavenCentral()
        maven(url = "https://jitpack.io") {
            content {
                includeGroup("com.github.topjohnwu.libsu")
                includeGroup("com.github.stfalcon-studio")
                includeGroup("com.github.chrisbanes")
                includeGroup("com.github.T8RIN.QuickieExtended")
            }
        }
    }
}

rootProject.name = "GoyimStore"
include(":app")
