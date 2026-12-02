package com.goon.mobile

import android.app.UiModeManager
import android.content.Context
import android.content.pm.ActivityInfo
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Bundle
import android.util.Log
import android.util.TypedValue
import android.view.View
import java.lang.ref.WeakReference

import com.facebook.react.ReactActivity
import com.facebook.react.ReactActivityDelegate
import com.facebook.react.defaults.DefaultNewArchitectureEntryPoint.fabricEnabled
import com.facebook.react.defaults.DefaultReactActivityDelegate

import com.reactnative.googlecast.api.RNGCCastContext

import expo.modules.ReactActivityDelegateWrapper

/**
 * Jedyna aktywnosc Reacta w aplikacji. Wejscie dla Android TV (`.TvMainActivity`,
 * LEANBACK_LAUNCHER) to w manifescie activity-alias na te klase, a nie osobna klasa.
 *
 * Dlaczego (najczestszy crash na telewizorach do 2026-10): osobna `TvMainActivity :
 * MainActivity()` byla DRUGA ReactActivity na tym samym ReactInstanceManager. Na telewizorze
 * obie potrafily zyc naraz (launcher TV startuje Tv, a intent MAIN/VIEW, Cast albo Recents
 * wchodzi w MainActivity) i pauza tej, ktora nie byla "current", walila asercja
 * `Unable to pause activity TvMainActivity`. Jedna klasa + `singleTask` = jedna instancja.
 *
 * Blokada pionu: nie w manifescie (alias nie moze jej nadpisac, a telewizor ma ekran na stale
 * poziomy i pionowa aplikacja wychodzi waskim paskiem), tylko tutaj, przed `super.onCreate`,
 * i TYLKO poza telewizorem. Na TV nie wolno wolac `setRequestedOrientation` (relaunch tuz po
 * starcie i bialy ekran, sprawdzone 2026-09-17). Telefon startuje niemal zawsze w pionie,
 * wiec zadanie pionu nie zmienia konfiguracji; gdyby zmienilo, `configChanges` w manifescie
 * obsluguje orientation|screenSize bez odtwarzania aktywnosci.
 */
open class MainActivity : ReactActivity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    // Tablet (krotszy bok >= 600 dp) zostaje bez blokady: pion na tablecie trzymanym w poziomie
    // to waski pasek, a zdjecie blokady z JS (src/lib/tablet.ts) i tak przychodzi chwile pozniej.
    if (!isTelevision() && resources.configuration.smallestScreenWidthDp < 600) {
      requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_PORTRAIT
    }
    // Set the theme to AppTheme BEFORE onCreate to support
    // coloring the background, status bar, and navigation bar.
    // This is required for expo-splash-screen.
    setTheme(R.style.AppTheme);
    super.onCreate(null)

    // Cast wymaga inicjalizacji z Activity. Owinięte w try, bo `CastContext` sięga po
    // Google Play Services, a mamy użytkowników na systemach bez GMS (LineageOS, zob.
    // GOON-3B) i sideload na zegarku. Tam ma po prostu nie być castowania, a nie crash
    // przy starcie. Sama biblioteka zgłasza wtedy brak urządzeń i przycisk się nie pokaże.
    try {
      RNGCCastContext.getSharedInstance(this)
    } catch (e: Throwable) {
      Log.w("Goon", "Cast niedostepny na tym urzadzeniu: " + e.javaClass.simpleName)
    }

    installFocusRing()
  }

  // Obwodka wokol elementu z fokusem pilota (Fire TV, Android TV, klawiatura).
  //
  // Pilot chodzi po zwyklych przyciskach RN, ale nic nie pokazywalo, gdzie jest fokus
  // (zgloszenie 7768ae0c, Fire TV): widoki RN maja wlasne tlo bez stanu "focused", Android TV
  // nie rysuje systemowego podswietlenia, a RN 0.76 na Androidzie nie przekazuje onFocus/onBlur
  // do JS (sprawdzone 2026-10-15 na emulatorze: przycisk ma fokus, zdarzenie nie przychodzi).
  // Dlatego natywnie: przy kazdej zmianie fokusu nowy widok dostaje foreground z obwodka,
  // a poprzedni odzyskuje swoj. W trybie dotykowym (telefon) nic nie rysujemy.
  private var ringView: WeakReference<View>? = null
  private var ringPrevForeground: Drawable? = null

  private fun installFocusRing() {
    window.decorView.viewTreeObserver.addOnGlobalFocusChangeListener { _, newFocus ->
      ringView?.get()?.let { it.foreground = ringPrevForeground }
      ringView = null
      ringPrevForeground = null
      if (newFocus == null || newFocus.isInTouchMode) return@addOnGlobalFocusChangeListener
      ringPrevForeground = newFocus.foreground
      newFocus.foreground = makeFocusRing()
      ringView = WeakReference(newFocus)
    }
  }

  private fun makeFocusRing(): Drawable {
    val dp = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, 1f, resources.displayMetrics)
    return GradientDrawable().apply {
      shape = GradientDrawable.RECTANGLE
      cornerRadius = 12 * dp
      setStroke((3 * dp).toInt(), 0xFFF5EDE0.toInt())
    }
  }

  private fun isTelevision(): Boolean {
    val uiMode = getSystemService(Context.UI_MODE_SERVICE) as? UiModeManager
    if (uiMode?.currentModeType == Configuration.UI_MODE_TYPE_TELEVISION) return true
    return packageManager.hasSystemFeature(PackageManager.FEATURE_LEANBACK)
  }

  /**
   * Returns the name of the main component registered from JavaScript. This is used to schedule
   * rendering of the component.
   */
  override fun getMainComponentName(): String = "main"

  /**
   * Returns the instance of the [ReactActivityDelegate]. We use [DefaultReactActivityDelegate]
   * which allows you to enable New Architecture with a single boolean flags [fabricEnabled]
   */
  override fun createReactActivityDelegate(): ReactActivityDelegate {
    return ReactActivityDelegateWrapper(
          this,
          BuildConfig.IS_NEW_ARCHITECTURE_ENABLED,
          object : DefaultReactActivityDelegate(
              this,
              mainComponentName,
              fabricEnabled
          ){})
  }

  /**
    * Align the back button behavior with Android S
    * where moving root activities to background instead of finishing activities.
    * @see <a href="https://developer.android.com/reference/android/app/Activity#onBackPressed()">onBackPressed</a>
    */
  override fun invokeDefaultOnBackPressed() {
      if (Build.VERSION.SDK_INT <= Build.VERSION_CODES.R) {
          if (!moveTaskToBack(false)) {
              // For non-root activities, use the default implementation to finish them.
              super.invokeDefaultOnBackPressed()
          }
          return
      }

      // Use the default back button implementation on Android S
      // because it's doing more than [Activity.moveTaskToBack] in fact.
      super.invokeDefaultOnBackPressed()
  }
}
